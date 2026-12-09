"""SSE Load & Soak Test Suite (Sprint 6 Part B).

Verifies:
  - 50+ concurrent streaming /v1/chat/completions sessions complete cleanly
  - Slow-draining readers don't leak active stream counters or background tasks
  - Abrupt mid-stream client disconnects clean up with zero dangling streams
  - Bounded memory growth under concurrent failover load (tracemalloc)
  - Zero secret leakage under concurrent failover load
"""

from __future__ import annotations

import asyncio
import json
import os
import tracemalloc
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
from api.app.telemetry import REGISTRY
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider
from tests.security.test_studios_image_and_voice import _add_key, _load_mock_server

CONCURRENT_STREAMS = int(os.getenv("VELQORA_SOAK_CONCURRENCY", "55"))
GOOGLE_KEY_MARKER = "test-google-key-soak-sentinel-01"
GROQ_KEY_MARKER = "test-groq-key-soak-sentinel-02"


def _make_stack() -> tuple[Any, Any]:
    """Build integrated Zone 3 API + Zone 4 Key Broker + Mock Provider stack."""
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
            user_threshold=5000,
            global_threshold=10000,
        ),
    )

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_rate_limit_window_seconds=60,
        chat_rate_limit_user_max=1000,
        chat_rate_limit_ip_max=1000,
        chat_max_failover_attempts=3,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    chat_limiter = InMemoryAuthRateLimiter(
        window_seconds=60,
        ip_max=1000,
        account_max=1000,
        lockout_threshold=9999,
        lockout_base_seconds=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=InMemoryAuthRepository(metadata_source=vault_repo),
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(
            window_seconds=60,
            ip_max=1000,
            account_max=1000,
            lockout_threshold=9999,
            lockout_base_seconds=1,
        ),
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        chat_rate_limiter=chat_limiter,
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=mock_transport,
    )
    return api_app, broker_app


def _register_and_unlock_workspace(
    sync_client: TestClient,
    email: str,
) -> tuple[str, dict[str, str]]:
    """Register user, connect 2 Tier 1 keys to unlock workspace, and return (csrf, cookies)."""
    pwd = "CorrectHorseBattery99!"
    sync_client.post(
        "/v1/auth/signup",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    login = sync_client.post(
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
    reauth = sync_client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": pwd},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth.status_code == 200, reauth.text
    body = reauth.json()
    next_csrf = str(body["csrf_token"])
    reauth_tok = str(body["reauth_token"])

    _add_key(sync_client, "google-ai-studio", GOOGLE_KEY_MARKER, next_csrf, reauth_tok)
    _add_key(sync_client, "groq", GROQ_KEY_MARKER, next_csrf, reauth_tok)
    cookies = {k: v for k, v in sync_client.cookies.items()}
    return next_csrf, cookies


@pytest.mark.asyncio
async def test_concurrent_sse_streams_complete_with_cleanup() -> None:
    """50+ concurrent async SSE streams all complete with zero leaked counters or tasks."""
    REGISTRY.reset()
    api_app, broker_app = _make_stack()
    baseline_tasks = len(asyncio.all_tasks())

    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as sync_client,
    ):
        csrf, cookies = _register_and_unlock_workspace(
            sync_client, "soak-user@example.com"
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_app),
            base_url="https://testserver",
            cookies=cookies,
        ) as async_client:

            async def _single_stream(idx: int) -> dict[str, Any]:
                chunks: list[str] = []
                async with async_client.stream(
                    "POST",
                    "/v1/chat/completions",
                    json={
                        "model": "auto",
                        "messages": [{"role": "user", "content": f"soak stream {idx}"}],
                        "stream": True,
                        "agent_mode": "general",
                    },
                    headers={
                        "Origin": ORIGIN,
                        "X-CSRF-Token": csrf,
                        "Accept": "text/event-stream",
                        "X-Mock-delay-ms": "0",
                    },
                ) as response:
                    assert response.status_code == 200
                    async for line in response.aiter_lines():
                        if line.startswith("data: "):
                            chunks.append(line[len("data: ") :])
                return {"idx": idx, "chunks": len(chunks), "done": "[DONE]" in chunks}

            results = await asyncio.gather(
                *[_single_stream(i) for i in range(CONCURRENT_STREAMS)]
            )

    assert len(results) == CONCURRENT_STREAMS
    assert all(r["done"] for r in results)
    assert REGISTRY.active_sse_streams == 0
    await asyncio.sleep(0)
    assert len(asyncio.all_tasks()) <= baseline_tasks

    metrics_text = REGISTRY.prometheus_text()
    assert GOOGLE_KEY_MARKER not in metrics_text
    assert GROQ_KEY_MARKER not in metrics_text


@pytest.mark.asyncio
async def test_slow_draining_reader_no_leak() -> None:
    """Concurrent slow-draining SSE readers complete cleanly with active_sse_streams == 0."""
    REGISTRY.reset()
    api_app, broker_app = _make_stack()

    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as sync_client,
    ):
        csrf, cookies = _register_and_unlock_workspace(
            sync_client, "slow-reader@example.com"
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_app),
            base_url="https://testserver",
            cookies=cookies,
        ) as async_client:

            async def _slow_reader(idx: int) -> bool:
                saw_done = False
                async with async_client.stream(
                    "POST",
                    "/v1/chat/completions",
                    json={
                        "model": "auto",
                        "messages": [{"role": "user", "content": f"slow reader {idx}"}],
                        "stream": True,
                        "agent_mode": "general",
                    },
                    headers={
                        "Origin": ORIGIN,
                        "X-CSRF-Token": csrf,
                        "Accept": "text/event-stream",
                    },
                ) as response:
                    assert response.status_code == 200
                    async for line in response.aiter_lines():
                        if line.startswith("data: "):
                            await asyncio.sleep(0.005)
                            if line == "data: [DONE]":
                                saw_done = True
                return saw_done

            outcomes = await asyncio.gather(*[_slow_reader(i) for i in range(10)])
            assert all(outcomes)

        assert REGISTRY.active_sse_streams == 0
        r = sync_client.get("/v1/status", headers={"Origin": ORIGIN})
        assert r.status_code == 200


@pytest.mark.asyncio
async def test_mid_stream_disconnect_cleanup() -> None:
    """Abrupt mid-stream client disconnects decrement active_sse_streams back to 0 cleanly."""
    REGISTRY.reset()
    api_app, broker_app = _make_stack()

    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as sync_client,
    ):
        csrf, cookies = _register_and_unlock_workspace(
            sync_client, "disconnect@example.com"
        )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_app),
            base_url="https://testserver",
            cookies=cookies,
        ) as async_client:

            async def _abrupt_disconnect(idx: int) -> int:
                seen = 0
                async with async_client.stream(
                    "POST",
                    "/v1/chat/completions",
                    json={
                        "model": "auto",
                        "messages": [{"role": "user", "content": f"disconnect {idx}"}],
                        "stream": True,
                        "agent_mode": "general",
                    },
                    headers={
                        "Origin": ORIGIN,
                        "X-CSRF-Token": csrf,
                        "Accept": "text/event-stream",
                    },
                ) as response:
                    assert response.status_code == 200
                    async for line in response.aiter_lines():
                        if line:
                            seen += 1
                        if seen >= 2:
                            break
                return seen

            counts = await asyncio.gather(*[_abrupt_disconnect(i) for i in range(15)])
            assert all(c >= 2 for c in counts)

        await asyncio.sleep(0.01)
        assert REGISTRY.active_sse_streams == 0

        r = sync_client.get("/v1/status", headers={"Origin": ORIGIN})
        assert r.status_code == 200


@pytest.mark.asyncio
async def test_bounded_memory_growth_under_failover_load() -> None:
    """Concurrent 429 failover SSE streams keep memory bounded and leak zero secrets."""
    REGISTRY.reset()
    api_app, broker_app = _make_stack()

    tracemalloc.start()
    try:
        with (
            TestClient(broker_app),
            TestClient(api_app, base_url="https://testserver") as sync_client,
        ):
            csrf, cookies = _register_and_unlock_workspace(
                sync_client, "memory@example.com"
            )
            snap_before = tracemalloc.take_snapshot()

            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api_app),
                base_url="https://testserver",
                cookies=cookies,
            ) as async_client:

                async def _failover_stream(idx: int) -> int:
                    chunks = 0
                    scenarios = (
                        {"groq": "mock-429-rpm", "google-ai-studio": "mock-ok"}
                        if idx % 2 == 0
                        else {"google-ai-studio": "mock-ok"}
                    )
                    async with async_client.stream(
                        "POST",
                        "/v1/chat/completions",
                        json={
                            "model": "auto",
                            "messages": [
                                {"role": "user", "content": f"failover soak {idx}"}
                            ],
                            "stream": True,
                            "agent_mode": "general",
                        },
                        headers={
                            "Origin": ORIGIN,
                            "X-CSRF-Token": csrf,
                            "Accept": "text/event-stream",
                            "X-Mock-Provider-Scenarios": json.dumps(scenarios),
                        },
                    ) as response:
                        assert response.status_code == 200
                        async for line in response.aiter_lines():
                            if line.startswith("data: "):
                                chunks += 1
                    return chunks

                results = await asyncio.gather(
                    *[_failover_stream(i) for i in range(24)]
                )
                assert all(r > 0 for r in results)

            snap_after = tracemalloc.take_snapshot()
            diffs = snap_after.compare_to(snap_before, "lineno")
            net_growth_bytes = sum(d.size_diff for d in diffs if d.size_diff > 0)
            # Net growth under 24 concurrent failover streams must stay well below 25 MB
            assert net_growth_bytes < 25 * 1024 * 1024
    finally:
        tracemalloc.stop()

    assert REGISTRY.active_sse_streams == 0
    metrics_text = REGISTRY.prometheus_text()
    assert GOOGLE_KEY_MARKER not in metrics_text
    assert GROQ_KEY_MARKER not in metrics_text
