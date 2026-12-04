"""Automated Sentinel Secret-Leak Test Suite (VELQORA Sprint 1 Part C).

Injects ``gsk_SENTINEL_0123456789abcdef`` and exercises every failure path across
api/, key-broker/, and mock-server/:
  400, 401, 403, 404, 422, 429, 500, upstream timeout, hung socket,
  malformed stream/JSON, broker unavailable, broker 5xx, DB failure,
  and unhandled exception.

Captures and inspects:
  1. Application logs (stdout StreamHandler AND FileHandler)
  2. Sentry events captured via a stub transport through sentry_before_send
  3. HTTP response bodies and headers
  4. Exception string representations and formatted tracebacks

Asserts ZERO occurrences of the sentinel in raw, Base64, URL-encoded, and hex forms.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import sys
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx
from app.core.anomaly import (
    DecryptRateMonitor,
    InMemorySlidingWindowCounter,
    LoggingAlertSink,
)
from app.core.config import BrokerSettings
from app.core.logging import RedactingJsonFormatter as BrokerRedactingFormatter
from app.core.logging import sentry_before_send as broker_sentry_before_send
from app.core.service_auth import InMemoryReplayStore
from app.db.repository import InMemoryVaultRepository
from app.main import create_app as create_broker_app
from conftest import StubLocalKms, export_ed25519_private_b64, generate_ed25519_pair
from fastapi.testclient import TestClient

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.logging import RedactingJsonFormatter as ApiRedactingFormatter
from api.app.core.logging import format_exception_without_locals, sentry_before_send
from api.app.core.passwords import PasswordService
from api.app.core.provider_tester import HttpProviderTester
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.main import create_app as create_api_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

SENTINEL = "gsk_SENTINEL_0123456789abcdef"
SENTINEL_B64 = base64.b64encode(SENTINEL.encode("utf-8")).decode("ascii")
SENTINEL_URL = urllib.parse.quote(SENTINEL, safe="")
SENTINEL_HEX = SENTINEL.encode("utf-8").hex()

FORBIDDEN_REPRESENTATIONS: tuple[tuple[str, str], ...] = (
    ("raw", SENTINEL),
    ("base64", SENTINEL_B64),
    ("url_encoded", SENTINEL_URL),
    ("hex", SENTINEL_HEX),
)

REPO_ROOT = Path(__file__).resolve().parents[2]


class _StubSentryTransport:
    """In-memory stub Sentry transport running events through before_send hooks."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def capture(self, event: dict[str, Any], *, zone: str = "api") -> None:
        hook = sentry_before_send if zone == "api" else broker_sentry_before_send
        scrubbed = hook(event, {})
        self.events.append(scrubbed)


class _DynamicTransport(httpx.AsyncBaseTransport):
    """Switchable HTTP transport simulating upstream provider failure modes."""

    def __init__(self) -> None:
        self.mode: str = "ok"

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.mode == "ok":
            return httpx.Response(200, json={"object": "list", "data": []})
        if self.mode == "401":
            return httpx.Response(
                401,
                json={"error": {"message": f"Invalid key {SENTINEL}"}},
                headers={"X-Upstream-Echo": SENTINEL},
            )
        if self.mode == "403":
            return httpx.Response(403, text=f"Forbidden for {SENTINEL}")
        if self.mode == "429":
            return httpx.Response(
                429, headers={"Retry-After": "30"}, text=f"Rate limit {SENTINEL}"
            )
        if self.mode == "timeout":
            raise httpx.ReadTimeout(f"Timeout sending {SENTINEL}", request=request)
        if self.mode == "hung_socket":
            raise httpx.ReadError(f"Socket hangup with {SENTINEL}", request=request)
        if self.mode == "malformed_stream":
            return httpx.Response(
                200,
                content=f'{{"broken": "{SENTINEL}"'.encode(),
                headers={"content-type": "application/json"},
            )
        return httpx.Response(503, text=f"Upstream 503 {SENTINEL}")


class _FailingDbAuthRepo(InMemoryAuthRepository):
    """Auth repository wrapper that can inject a simulated DB failure on demand."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fail_list_keys: bool = False

    async def list_key_metadata(self, user_id: str) -> list[Any]:
        if self.fail_list_keys:
            raise RuntimeError(f"DB connection lost while querying keys ({SENTINEL})")
        return await super().list_key_metadata(user_id)


def _assert_zero_sentinel_leaks(channel: str, text: str) -> None:
    lowered = text.lower()
    for kind, needle in FORBIDDEN_REPRESENTATIONS:
        assert needle not in text, f"Sentinel ({kind}) leaked in {channel}!"
        assert needle.lower() not in lowered, (
            f"Sentinel ({kind}, case-folded) leaked in {channel}!"
        )


def test_sentinel_secret_never_leaks_across_all_failure_paths(tmp_path: Path) -> None:
    # 1. Attach both stdout StreamHandler and FileHandler with RedactingJsonFormatter
    stdout_buf = io.StringIO()
    log_file = tmp_path / "velqora-sentinel-audit.log"

    stream_handler = logging.StreamHandler(stdout_buf)
    stream_handler.setFormatter(ApiRedactingFormatter())
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(BrokerRedactingFormatter())

    root_logger = logging.getLogger()
    orig_handlers = list(root_logger.handlers)
    orig_level = root_logger.level
    root_logger.handlers = [stream_handler, file_handler]
    root_logger.setLevel(logging.DEBUG)

    sentry_transport = _StubSentryTransport()
    captured_responses: list[tuple[str, str, dict[str, str]]] = []
    captured_exceptions: list[str] = []

    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)
    vault_repo = InMemoryVaultRepository()
    broker_cfg = BrokerSettings(service_auth_public_key=pub_b64)
    broker_app = create_broker_app(
        cfg=broker_cfg,
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=100,
            global_threshold=500,
        ),
    )

    upstream_transport = _DynamicTransport()
    auth_repo = _FailingDbAuthRepo(metadata_source=vault_repo)
    key_test_limiter = InMemoryAuthRateLimiter(
        window_seconds=60,
        ip_max=50,
        account_max=8,
        lockout_threshold=9999,
        lockout_base_seconds=1,
    )
    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    broker_transport = httpx.ASGITransport(app=broker_app)
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(ip_max=200, account_max=200),
        key_test_rate_limiter=key_test_limiter,
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=broker_transport,
        ),
        provider_tester=HttpProviderTester(
            app_env="test",
            mock_provider_url="http://mock-server.test",
            registry_dir=REPO_ROOT / "registry",
            timeout_seconds=1.0,
            transport=upstream_transport,
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )

    # Mount a test-only route to trigger a real 500 unhandled exception with sentinel in frame
    @api_app.post("/v1/internal-test-boom")
    async def _boom_route() -> dict[str, str]:
        local_secret = SENTINEL
        raise RuntimeError(f"Unhandled boom carrying {local_secret}")

    def _record(label: str, resp: httpx.Response) -> None:
        captured_responses.append((label, resp.text, dict(resp.headers)))

    try:
        with (
            TestClient(broker_app),
            TestClient(
                api_app, base_url="https://testserver", raise_server_exceptions=False
            ) as c,
        ):
            # 401 unauthenticated with sentinel in payload & header
            _record(
                "401_unauth",
                c.post(
                    "/v1/keys",
                    json={"provider_id": "groq", "api_key": SENTINEL},
                    headers={"Origin": ORIGIN, "X-Request-Id": f"req-{SENTINEL}"},
                ),
            )

            # Signup, login, reauth
            c.post(
                "/v1/auth/signup",
                json={
                    "email": "sentinel@example.com",
                    "password": "CorrectHorseBattery99!",
                    "turnstile_token": "mock-turnstile-pass",
                },
                headers={"Origin": ORIGIN},
            )
            login = c.post(
                "/v1/auth/login",
                json={
                    "email": "sentinel@example.com",
                    "password": "CorrectHorseBattery99!",
                    "turnstile_token": "mock-turnstile-pass",
                },
                headers={"Origin": ORIGIN},
            )
            csrf = str(login.json()["csrf_token"])

            # 403 missing re-auth with sentinel
            _record(
                "403_no_reauth",
                c.post(
                    "/v1/keys",
                    json={"provider_id": "groq", "api_key": SENTINEL},
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                ),
            )

            # 403 bad CSRF with sentinel
            _record(
                "403_bad_csrf",
                c.post(
                    "/v1/keys",
                    json={"provider_id": "groq", "api_key": SENTINEL},
                    headers={"Origin": ORIGIN, "X-CSRF-Token": SENTINEL},
                ),
            )

            # Re-auth
            reauth = c.post(
                "/v1/auth/reauth",
                json={"method": "password", "assertion": "CorrectHorseBattery99!"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            csrf = str(reauth.json()["csrf_token"])
            grant = str(reauth.json()["reauth_token"])

            # 400 malformed JSON body containing sentinel
            _record(
                "400_malformed_json",
                c.post(
                    "/v1/keys",
                    content=f'{{"provider_id": "groq", "api_key": "{SENTINEL}"',
                    headers={
                        "Origin": ORIGIN,
                        "X-CSRF-Token": csrf,
                        "X-Reauth-Token": grant,
                        "Content-Type": "application/json",
                    },
                ),
            )

            # 422 validation error with sentinel
            _record(
                "422_validation",
                c.post(
                    "/v1/keys",
                    json={"provider_id": "", "api_key": SENTINEL},
                    headers={
                        "Origin": ORIGIN,
                        "X-CSRF-Token": csrf,
                        "X-Reauth-Token": grant,
                    },
                ),
            )

            # Store sentinel key cleanly
            stored = c.post(
                "/v1/keys",
                json={"provider_id": "groq", "api_key": SENTINEL},
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": csrf,
                    "X-Reauth-Token": grant,
                },
            )
            assert stored.status_code == 201
            _record("201_store", stored)
            key_id = str(stored.json()["key_id"])

            # 404 nonexistent key test
            _record(
                "404_missing_key",
                c.post(
                    f"/v1/keys/{uuid.uuid4()}/test",
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                ),
            )

            # Exercise upstream failure modes on /v1/keys/{key_id}/test:
            # timeout, hung socket, malformed stream, 429, 503, 401, 403
            for mode in (
                "timeout",
                "hung_socket",
                "malformed_stream",
                "429",
                "503",
                "403",
                "401",
            ):
                # Keep status active so subsequent modes still unwrap the sentinel
                vault_repo.key_metadata[key_id].status = "active"
                upstream_transport.mode = mode
                r = c.post(
                    f"/v1/keys/{key_id}/test",
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                )
                assert r.status_code == 200
                _record(f"test_mode_{mode}", r)

            # 429 rate limit exceeded on /v1/keys/{key_id}/test (account_max=8, already ran 7)
            vault_repo.key_metadata[key_id].status = "active"
            upstream_transport.mode = "ok"
            _record(
                "test_8th_ok",
                c.post(
                    f"/v1/keys/{key_id}/test",
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                ),
            )
            r_429 = c.post(
                f"/v1/keys/{key_id}/test",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert r_429.status_code == 429
            _record("429_rate_limit", r_429)

            # Reset rate limiter for broker & DB failure paths
            api_app.state.key_test_rate_limiter = InMemoryAuthRateLimiter(
                window_seconds=60,
                ip_max=50,
                account_max=50,
                lockout_threshold=9999,
                lockout_base_seconds=1,
            )

            # Broker 5xx (kill-switch active -> 503)
            broker_cfg.key_broker_kill_switch = True
            r_503 = c.post(
                f"/v1/keys/{key_id}/test",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert r_503.status_code == 503
            _record("broker_503_killswitch", r_503)
            broker_cfg.key_broker_kill_switch = False

            # Broker unavailable (ConnectError)
            orig_broker_client = api_app.state.broker_client

            def _broker_down(req: httpx.Request) -> httpx.Response:
                raise httpx.ConnectError(f"Broker unreachable {SENTINEL}", request=req)

            api_app.state.broker_client = BrokerClient(
                base_url="http://key-broker.test",
                private_key_b64=priv_b64,
                transport=httpx.MockTransport(_broker_down),
            )
            r_down = c.post(
                f"/v1/keys/{key_id}/test",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert r_down.status_code == 503
            _record("broker_unavailable", r_down)
            api_app.state.broker_client = orig_broker_client

            # DB failure (500)
            auth_repo.fail_list_keys = True
            r_db = c.post(
                f"/v1/keys/{key_id}/test",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert r_db.status_code == 500
            _record("db_failure_500", r_db)
            auth_repo.fail_list_keys = False

            # Unhandled 500 exception carrying sentinel in local var & message
            r_500 = c.post(
                "/v1/internal-test-boom",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert r_500.status_code == 500
            _record("unhandled_500", r_500)

        # Capture Sentry events (both api and key-broker hooks) and formatted exception tracebacks
        try:
            secret_local = SENTINEL
            raise RuntimeError(
                f"Provider error with {secret_local} / Authorization: Bearer {SENTINEL}"
            )
        except RuntimeError:
            exc_formatted = format_exception_without_locals(sys.exc_info())
            captured_exceptions.append(exc_formatted)
            for zone in ("api", "key-broker"):
                sentry_transport.capture(
                    {
                        "message": f"Captured error for {SENTINEL}",
                        "tags": {"api_key": SENTINEL, "provider": "groq"},
                        "contexts": {
                            "request": {
                                "headers": {
                                    "Authorization": f"Bearer {SENTINEL}",
                                    "Cookie": f"__Host-velqora_session={SENTINEL}",
                                }
                            }
                        },
                        "breadcrumbs": {
                            "values": [
                                {
                                    "message": f"Sent {SENTINEL}",
                                    "data": {"token": SENTINEL},
                                }
                            ]
                        },
                        "exception": {
                            "values": [
                                {
                                    "type": "RuntimeError",
                                    "value": f"Failed: {SENTINEL}",
                                    "stacktrace": {
                                        "frames": [
                                            {
                                                "filename": "keys.py",
                                                "function": "test_key",
                                                "vars": {"plaintext": SENTINEL},
                                            }
                                        ]
                                    },
                                }
                            ]
                        },
                    },
                    zone=zone,
                )
    finally:
        stream_handler.flush()
        file_handler.flush()
        file_handler.close()
        root_logger.handlers = orig_handlers
        root_logger.setLevel(orig_level)

    # Assert ZERO sentinel occurrences (raw, base64, url-encoded, hex) across ALL 4 channels:
    # 1. Stdout + File logs
    _assert_zero_sentinel_leaks("stdout_logs", stdout_buf.getvalue())
    _assert_zero_sentinel_leaks("file_logs", log_file.read_text(encoding="utf-8"))

    # 2. Sentry events
    assert len(sentry_transport.events) == 2
    _assert_zero_sentinel_leaks("sentry_events", json.dumps(sentry_transport.events))

    # 3. HTTP response bodies & headers
    for label, body, headers in captured_responses:
        _assert_zero_sentinel_leaks(f"http_body:{label}", body)
        _assert_zero_sentinel_leaks(f"http_headers:{label}", json.dumps(headers))

    # 4. Formatted exception strings & tracebacks
    for exc_str in captured_exceptions:
        _assert_zero_sentinel_leaks("formatted_exception", exc_str)
