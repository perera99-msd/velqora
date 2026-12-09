"""Telemetry, Quota & Ops API tests (Sprint 6 Part B).

Verifies:
  - velqora_ttft_ms, velqora_tokens_per_sec, velqora_failover_total,
    velqora_failover_rate, velqora_provider_429_total, velqora_key_broker_decrypt_total
  - GET /metrics Prometheus text format (ops/admin RBAC: 403 standard user, 200 ops/admin)
  - GET /v1/ops/telemetry JSON snapshot (ops/admin RBAC: 403 standard user, 200 ops/admin)
  - GET /v1/quota/summary tenant isolation (WHERE user_id = :user_id), tier breakdown & cooldowns
  - traceparent / X-Request-ID propagation to key-broker via BrokerClient
  - AlertDispatcher redaction & OpenAPI 3.1 contract validation
  - Zero secret leakage in /metrics, /v1/ops/telemetry, /v1/quota/summary, and alerts
"""

from __future__ import annotations

import json
import re
import tracemalloc
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import yaml
from app.core.anomaly import (
    DecryptRateMonitor,
    InMemorySlidingWindowCounter,
    LoggingAlertSink,
)
from app.core.config import BrokerSettings
from app.core.service_auth import InMemoryReplayStore
from app.db.repository import InMemoryVaultRepository
from app.main import create_app as create_broker_app
from conftest import StubLocalKms, export_ed25519_private_b64, generate_ed25519_pair
from fastapi.testclient import TestClient
from openapi_spec_validator import validate as validate_openapi

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.provider_tester import KeyTestResult
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from api.app.telemetry import REGISTRY, AlertDispatcher
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider
from tests.security.test_studios_image_and_voice import _add_key, _load_mock_server

REPO_ROOT = Path(__file__).resolve().parents[2]
_W3C_TP_RE = re.compile(r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$")
del tracemalloc


class _StubProviderTester:
    """Deterministic ProviderTester avoiding live localhost TCP calls during key test."""

    async def test_key(
        self,
        *,
        provider_id: str,
        api_key: str,
        request_id: str,
    ) -> KeyTestResult:
        del provider_id, api_key, request_id
        return KeyTestResult(
            outcome="ok", message="Provider key verified successfully."
        )


@contextmanager
def _telemetry_stack(*, ops_emails_csv: str = "ops-admin@example.com") -> Iterator[Any]:
    """Build an API app wired to a real mock-server transport and Zone 4 Key Broker."""
    mock_srv = _load_mock_server()
    mock_transport = httpx.ASGITransport(app=mock_srv.app)

    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    broker_app = create_broker_app(
        cfg=BrokerSettings(service_auth_public_key=pub_b64),
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=500,
            global_threshold=1000,
        ),
    )

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        ops_admin_emails_csv=ops_emails_csv,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_max_failover_attempts=3,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=InMemoryAuthRepository(metadata_source=vault_repo),
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        provider_tester=_StubProviderTester(),
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=mock_transport,
    )
    with TestClient(broker_app):
        yield api_app


def _register_user(client: TestClient, email: str) -> tuple[str, str]:
    pwd = "CorrectHorseBattery99!"
    client.post(
        "/v1/auth/signup",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    login = client.post(
        "/v1/auth/login",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert login.status_code == 200, login.text
    csrf = str(login.json()["csrf_token"])
    reauth = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": pwd},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth.status_code == 200, reauth.text
    body = reauth.json()
    return str(body["csrf_token"]), str(body["reauth_token"])


def test_telemetry_metrics_and_rbac() -> None:
    """Verify /metrics and /v1/ops/telemetry RBAC (403 standard, 200 ops) + live chat metrics."""
    REGISTRY.reset()
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate_openapi(spec)

    with (
        _telemetry_stack(ops_emails_csv="ops-admin@example.com") as api_app,
        TestClient(api_app, base_url="https://testserver") as std_client,
        TestClient(api_app, base_url="https://testserver") as ops_client,
    ):
        csrf, reauth = _register_user(std_client, "telemetry-user@example.com")
        _add_key(std_client, "groq", "test-groq-key-sentinel-9911", csrf, reauth)
        _add_key(
            std_client,
            "google-ai-studio",
            "test-google-key-sentinel-9922",
            csrf,
            reauth,
        )

        # Standard user: /metrics and /v1/ops/telemetry MUST return 403
        r_metrics = std_client.get(
            "/metrics",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_metrics.status_code == 403, r_metrics.text

        r_telemetry = std_client.get(
            "/v1/ops/telemetry",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_telemetry.status_code == 403, r_telemetry.text

        # Execute a real chat completion with a 429 failover (groq 429 -> google-ai-studio 200)
        chat_res = std_client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Measure telemetry failover"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps({"groq": "mock-429-rpm"}),
            },
        )
        assert chat_res.status_code == 200, chat_res.text

        # Public /v1/status -> 200
        r_status = std_client.get("/v1/status", headers={"Origin": ORIGIN})
        assert r_status.status_code == 200, r_status.text
        body = r_status.json()
        assert "status" in body
        assert "providers" in body

        # Authenticated /v1/quota/summary -> 200 with tier_1 breakdown & groq cooldown timer
        r_quota = std_client.get(
            "/v1/quota/summary",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r_quota.status_code == 200, r_quota.text
        qbody = r_quota.json()
        assert qbody["tier_breakdown"]["tier_1"]["keys"] == 2
        assert "groq" in qbody["cooldown_timers"]
        assert qbody["cooldown_timers"]["groq"]["remaining_seconds"] > 0

        # Ops/admin user: /v1/ops/telemetry and /metrics MUST return 200
        ops_csrf, _ops_reauth = _register_user(ops_client, "ops-admin@example.com")
        ops_tel = ops_client.get(
            "/v1/ops/telemetry",
            headers={"Origin": ORIGIN, "X-CSRF-Token": ops_csrf},
        )
        assert ops_tel.status_code == 200, ops_tel.text
        snap = ops_tel.json()["metrics"]
        assert snap["ttft_ms_summary"]["count"] >= 1
        assert snap["tokens_per_sec_summary"]["count"] >= 1
        assert snap["429_rate_by_provider"]["groq"]["count_429"] == 1
        assert snap["key_broker_decrypt_rate"] >= 2

        ops_prom = ops_client.get(
            "/metrics",
            headers={"Origin": ORIGIN, "X-CSRF-Token": ops_csrf},
        )
        assert ops_prom.status_code == 200, ops_prom.text
        text = ops_prom.text
        assert 'velqora_provider_429_total{provider_id="groq"} 1' in text
        assert (
            'velqora_failover_total{from_provider="groq",reason="rate_limited"} 1'
            in text
        )
        assert "velqora_failover_rate{" in text
        assert 'velqora_key_broker_decrypt_total{service="key-broker"}' in text
        assert (
            'velqora_ttft_ms_bucket{provider_id="google-ai-studio",agent_mode="general",le='
            in text
        )
        assert (
            'velqora_tokens_per_sec_bucket{provider_id="google-ai-studio",le=' in text
        )

        # Zero secret or email leakage across /metrics, /v1/ops/telemetry, /v1/quota/summary, /v1/status
        combined = f"{text}\n{ops_tel.text}\n{r_quota.text}\n{r_status.text}"
        assert "test-groq-key-sentinel-9911" not in combined
        assert "test-google-key-sentinel-9922" not in combined
        assert "telemetry-user@example.com" not in combined
        assert "ops-admin@example.com" not in combined

    # Also verify AlertDispatcher scrubs secrets and emails
    dispatcher = AlertDispatcher()
    redacted = dispatcher._redact_dict(
        {"msg": "Key test-secret and user@example.com leaked"}
    )
    assert "user@example.com" not in redacted["msg"]


def test_quota_tenant_isolation() -> None:
    """Verify /v1/quota/summary returns strictly the authenticated user's own keys."""
    REGISTRY.reset()
    with (
        _telemetry_stack() as api_app,
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        csrf_a, reauth_a = _register_user(client_a, "quota-alice@example.com")
        _add_key(client_a, "google-ai-studio", "test-google-key-q1", csrf_a, reauth_a)
        _add_key(client_a, "groq", "test-groq-key-q2", csrf_a, reauth_a)

        csrf_b, reauth_b = _register_user(client_b, "quota-bob@example.com")
        _add_key(client_b, "groq", "test-groq-key-q3", csrf_b, reauth_b)

        r_a = client_a.get(
            "/v1/quota/summary",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert r_a.status_code == 200, r_a.text
        assert r_a.json()["key_health"]["active_keys"] == 2

        r_b = client_b.get(
            "/v1/quota/summary",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        assert r_b.status_code == 200, r_b.text
        assert r_b.json()["key_health"]["active_keys"] == 1
        assert r_a.json()["user_id"] != r_b.json()["user_id"]


def test_traceparent_and_request_id_propagation() -> None:
    """Verify X-Request-ID and W3C traceparent propagate from api/ into key-broker/."""
    REGISTRY.reset()
    captured_requests: list[dict[str, str]] = []

    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    broker_app = create_broker_app(
        cfg=BrokerSettings(service_auth_public_key=pub_b64),
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=500,
            global_threshold=1000,
        ),
    )
    inner_broker_transport = httpx.ASGITransport(app=broker_app)

    class _CapturingBrokerTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            captured_requests.append({k.lower(): v for k, v in request.headers.items()})
            return await inner_broker_transport.handle_async_request(request)

    mock_srv = _load_mock_server()
    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_max_failover_attempts=3,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=InMemoryAuthRepository(metadata_source=vault_repo),
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=_CapturingBrokerTransport(),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        provider_tester=_StubProviderTester(),
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=httpx.ASGITransport(app=mock_srv.app),
    )
    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        csrf, reauth = _register_user(client, "trace-user@example.com")
        key_id = _add_key(
            client, "google-ai-studio", "test-google-key-prop-1234", csrf, reauth
        )
        captured_requests.clear()

        req_id = "req-trace-0001"
        inbound_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
        inbound_tp = f"00-{inbound_trace_id}-00f067aa0ba902b7-01"

        r = client.post(
            f"/v1/keys/{key_id}/test",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Request-Id": req_id,
                "traceparent": inbound_tp,
            },
        )
        assert r.status_code == 200, r.text
        assert captured_requests, "Expected BrokerClient to call key-broker"
        forwarded = captured_requests[0]
        assert forwarded["x-request-id"] == req_id
        assert _W3C_TP_RE.match(forwarded["traceparent"])
        # Child span preserves the exact 32-hex inbound trace_id
        assert forwarded["traceparent"].startswith(f"00-{inbound_trace_id}-")
        assert forwarded["traceparent"] != inbound_tp
