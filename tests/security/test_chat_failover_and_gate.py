"""End-to-end tests for /v1/chat/completions gate, 429/401 failover, recovery & Sentinel."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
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

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
SENTINEL = "gsk_SENTINEL_0123456789abcdef"


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s2_router"
    cached = sys.modules.get(mod_name)
    if cached is not None:
        return cached
    target = REPO_ROOT / "mock-server" / "app" / "main.py"
    spec = importlib.util.spec_from_file_location(mod_name, target)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


@contextmanager
def _integrated_chat_stack(
    *,
    chat_user_max: int = 30,
) -> Iterator[
    tuple[
        TestClient,
        InMemoryVaultRepository,
        InMemoryProviderHealthTracker,
    ]
]:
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
            user_threshold=200,
            global_threshold=500,
        ),
    )

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_rate_limit_window_seconds=60,
        chat_rate_limit_user_max=chat_user_max,
        chat_rate_limit_ip_max=100,
        chat_max_failover_attempts=3,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    health_tracker = InMemoryProviderHealthTracker(
        default_cooldown_seconds=60,
        failure_threshold=2,
        failure_window_seconds=120,
        circuit_open_seconds=60,
    )
    chat_limiter = InMemoryAuthRateLimiter(
        window_seconds=60,
        ip_max=100,
        account_max=chat_user_max,
        lockout_threshold=9999,
        lockout_base_seconds=1,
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
        chat_rate_limiter=chat_limiter,
        health_tracker=health_tracker,
        provider_transport=mock_transport,
    )

    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        yield client, vault_repo, health_tracker


def _signup_login_and_reauth(client: TestClient, email_addr: str) -> tuple[str, str]:
    password = "CorrectHorseBattery99!"
    client.post(
        "/v1/auth/signup",
        json={
            "email": email_addr,
            "password": password,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    login_res = client.post(
        "/v1/auth/login",
        json={
            "email": email_addr,
            "password": password,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert login_res.status_code == 200
    csrf = str(login_res.json()["csrf_token"])
    reauth_res = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": password},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth_res.status_code == 200
    reauth_data = reauth_res.json()
    return str(reauth_data["csrf_token"]), str(reauth_data["reauth_token"])


def _add_key(
    client: TestClient,
    *,
    provider_id: str,
    api_key: str,
    csrf: str,
    reauth: str,
) -> str:
    res = client.post(
        "/v1/keys",
        json={"provider_id": provider_id, "api_key": api_key},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Reauth-Token": reauth},
    )
    assert res.status_code == 201
    return str(res.json()["key_id"])


def _parse_sse_stream(raw_text: str) -> tuple[list[tuple[str, dict[str, Any]]], str]:
    """Parse SSE frames into ([(event_name, json_payload)], combined_text_content)."""
    events: list[tuple[str, dict[str, Any]]] = []
    chunks_text: list[str] = []
    current_event = "message"
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = current_event
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data_lines.append(line.removeprefix("data:").strip())
        if not data_lines:
            continue
        payload_raw = "\n".join(data_lines)
        if payload_raw == "[DONE]":
            events.append((event_name, {"done": True}))
            continue
        parsed = json.loads(payload_raw)
        events.append((event_name, parsed))
        if event_name == "message":
            choices = parsed.get("choices") or []
            if choices:
                delta = choices[0].get("delta") or {}
                if delta.get("content"):
                    chunks_text.append(str(delta["content"]))
    return events, "".join(chunks_text)


def test_workspace_gate_and_chat_rate_limiting() -> None:
    with _integrated_chat_stack(chat_user_max=2) as (client, _, _):
        csrf, reauth = _signup_login_and_reauth(client, "gate-user@example.com")

        # Missing CSRF headers rejected with 403
        no_csrf = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "Hello"}]},
        )
        assert no_csrf.status_code == 403

        # 0 Tier 1 keys -> 403 onboarding_incomplete
        r0 = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "Hello"}]},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r0.status_code == 403
        assert r0.json()["error"]["code"] == "onboarding_incomplete"

        # 1 Tier 1 key + 1 Tier 2 key still < 2 Tier 1 -> 403 onboarding_incomplete
        _add_key(client, provider_id="groq", api_key=SENTINEL, csrf=csrf, reauth=reauth)
        _add_key(
            client,
            provider_id="zai",
            api_key="zai-dummy-local-1111",
            csrf=csrf,
            reauth=reauth,
        )

        # User rate limit is checked per request (request #2 hits limit before gate on #3)
        r1 = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "Hello"}]},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r1.status_code == 403
        assert r1.json()["error"]["code"] == "onboarding_incomplete"
        assert r1.json()["error"]["active_tier1_keys"] == 1

        # 3rd chat request within window hits per-user chat rate limit (429 + Retry-After)
        r2 = client.post(
            "/v1/chat/completions",
            json={"model": "auto", "messages": [{"role": "user", "content": "Hello"}]},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r2.status_code == 429
        assert "Retry-After" in r2.headers


@pytest.mark.asyncio
async def test_429_failover_401_invalidation_and_sentinel_leak_protection(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with _integrated_chat_stack() as (client, vault_repo, health_tracker):
        csrf, reauth = _signup_login_and_reauth(client, "failover@example.com")
        groq_kid = _add_key(
            client,
            provider_id="groq",
            api_key=SENTINEL,
            csrf=csrf,
            reauth=reauth,
        )
        google_kid = _add_key(
            client,
            provider_id="google-ai-studio",
            api_key="test-google-key-2222",
            csrf=csrf,
            reauth=reauth,
        )

        # 1. Groq (top scorer for general mode) returns 429 -> fails over to google-ai-studio
        res_429_failover = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "general",
                "messages": [{"role": "user", "content": "Write fib(n)"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps({"groq": "mock-429-rpm"}),
            },
        )
        assert res_429_failover.status_code == 200
        body = res_429_failover.json()
        assert body["object"] == "chat.completion"
        assert body["velqora_meta"]["provider_id"] == "google-ai-studio"
        assert body["velqora_meta"]["failover_count"] == 1
        assert body["velqora_meta"]["failover_events"][0]["from_provider_id"] == "groq"
        assert body["velqora_meta"]["failover_events"][0]["reason"] == "rate_limited"
        assert SENTINEL not in res_429_failover.text

        # Cooldown recorded in health_tracker for the user on groq
        owner_id = vault_repo.key_metadata[groq_kid].user_id
        health = await health_tracker.get_health(user_id=owner_id, provider_id="groq")
        assert health.state == "cooling_down"
        assert health.retry_after_seconds >= 1

        # Add openrouter-free so we have >=2 active Tier 1 keys even after invalidation
        or_kid = _add_key(
            client,
            provider_id="openrouter-free",
            api_key="test-or-key-3333",
            csrf=csrf,
            reauth=reauth,
        )

        # Clear groq cooldown to test 401 invalidation on primary groq -> fails over to google
        health_tracker._cooldowns.clear()
        res_401_failover = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "general",
                "messages": [{"role": "user", "content": "Review code"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps({"groq": "mock-401"}),
            },
        )
        assert res_401_failover.status_code == 200
        meta_401 = res_401_failover.json()["velqora_meta"]
        assert meta_401["provider_id"] == "google-ai-studio"
        assert meta_401["failover_events"][0]["reason"] == "invalid_credentials"

        # Verify groq key is now marked status='invalid' in metadata & immutable 'use' audit logged
        assert vault_repo.key_metadata[groq_kid].status == "invalid"
        keys_listing = client.get("/v1/keys").json()["keys"]
        status_map = {k["key_id"]: k["status"] for k in keys_listing}
        assert status_map[groq_kid] == "invalid"
        assert status_map[google_kid] == "active"
        assert status_map[or_kid] == "active"

        use_events = [a for a in vault_repo.audit_log if a.event == "use"]
        assert any(a.key_id == groq_kid for a in use_events)
        assert any(a.key_id == google_kid for a in use_events)

        # Subsequent request automatically skips invalid groq key (zero failover hops needed)
        res_after_inval = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "general",
                "messages": [{"role": "user", "content": "Next message"}],
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_after_inval.status_code == 200
        assert (
            res_after_inval.json()["velqora_meta"]["provider_id"] == "google-ai-studio"
        )
        assert res_after_inval.json()["velqora_meta"]["failover_count"] == 0

        # Sentinel MUST NEVER appear in logs
        assert SENTINEL not in caplog.text


def test_sse_midstream_recovery_deduplicates_tokens_and_exhaustion_is_safe(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    with _integrated_chat_stack() as (client, _, health_tracker):
        csrf, reauth = _signup_login_and_reauth(client, "sse-recovery@example.com")
        _add_key(client, provider_id="groq", api_key=SENTINEL, csrf=csrf, reauth=reauth)
        _add_key(
            client,
            provider_id="google-ai-studio",
            api_key="test-google-key-4444",
            csrf=csrf,
            reauth=reauth,
        )

        # 1. Groq drops mid-stream after "Partial tokens received ";
        # google-ai-studio continues with "mock-continuation-overlap" -> repeats prefix + new tail.
        sse_res = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "general",
                "stream": True,
                "messages": [{"role": "user", "content": "Explain SSE recovery"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {
                        "groq": "mock-midstream-error",
                        "google-ai-studio": "mock-continuation-overlap",
                    }
                ),
            },
        )
        assert sse_res.status_code == 200
        assert sse_res.headers["content-type"].startswith("text/event-stream")
        assert SENTINEL not in sse_res.text

        events, combined_text = _parse_sse_stream(sse_res.text)
        # Zero token duplication of "Partial tokens received "
        assert combined_text == "Partial tokens received recovered cleanly."
        assert combined_text.count("Partial tokens received ") == 1

        meta_events = [payload for name, payload in events if name == "velqora.meta"]
        assert len(meta_events) == 2
        assert meta_events[0]["provider_id"] == "groq"
        assert meta_events[0]["recovered_midstream"] is False
        assert meta_events[1]["provider_id"] == "google-ai-studio"
        assert meta_events[1]["recovered_midstream"] is True
        assert meta_events[1]["failover_count"] == 1
        assert events[-1][1].get("done") is True

        # 2. If all candidates return 429 pre-token -> clean 429 JSON (not broken SSE)
        exhausted_res = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "coding",
                "stream": True,
                "messages": [{"role": "user", "content": "Hello"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {
                        "groq": "mock-429-rpm",
                        "google-ai-studio": "mock-429-rpm",
                    }
                ),
            },
        )
        assert exhausted_res.status_code == 429
        assert exhausted_res.json()["error"]["code"] == "ALL_PROVIDERS_RATE_LIMITED"
        assert "Retry-After" in exhausted_res.headers
        assert SENTINEL not in exhausted_res.text

        # Next request while all providers are in cooldown returns 503 NO_ELIGIBLE_PROVIDERS
        cooled_down = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "general",
                "messages": [{"role": "user", "content": "Hello"}],
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert cooled_down.status_code == 503
        assert cooled_down.json()["error"]["code"] == "NO_ELIGIBLE_PROVIDERS"

        # 3. After cooldown clears, all candidates fail with 503 -> ALL_PROVIDERS_UNAVAILABLE
        health_tracker._cooldowns.clear()
        exhausted_503 = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "agent_mode": "general",
                "messages": [{"role": "user", "content": "Hello"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {
                        "groq": "mock-503",
                        "google-ai-studio": "mock-503",
                    }
                ),
            },
        )
        assert exhausted_503.status_code == 503
        assert exhausted_503.json()["error"]["code"] == "ALL_PROVIDERS_UNAVAILABLE"
        assert SENTINEL not in exhausted_503.text
        assert SENTINEL not in caplog.text
