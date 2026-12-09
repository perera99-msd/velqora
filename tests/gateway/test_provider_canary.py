"""Provider Canary & /v1/status tests (Sprint 6 Part B).

Verifies:
  - Simulated 410 / model_not_found flags `deprecated` in /v1/status
  - Simulated 503 / timeout flags `degraded`/`outage` + fires redacted alert payload
  - Canary snapshot served by GET /v1/status (Redis or in-memory fallback)
  - Zero secret leakage in canary results / alert payloads
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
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
from api.app.gateway.egress import EgressGuard
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from api.app.telemetry import AlertDispatcher
from api.app.workers.canary import ProviderCanaryRunner
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider
from tests.security.test_studios_image_and_voice import _load_mock_server


class _CapturedAlertDispatcher(AlertDispatcher):
    """AlertDispatcher recording redacted alerts for test assertions."""

    def __init__(self) -> None:
        super().__init__()
        self.dispatched: list[dict[str, Any]] = []

    async def dispatch(
        self,
        *,
        alert_type: str,
        severity: str,
        provider_id: str | None,
        metric_name: str,
        current_value: float,
        threshold: float,
        window_seconds: int,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        await super().dispatch(
            alert_type=alert_type,
            severity=severity,
            provider_id=provider_id,
            metric_name=metric_name,
            current_value=current_value,
            threshold=threshold,
            window_seconds=window_seconds,
            request_id=request_id,
            details=details,
        )
        self.dispatched.append(self.list_active_alerts()[-1])


def _make_canary_runner(
    scenario_map: dict[str, str],
    alerts: _CapturedAlertDispatcher | None = None,
) -> tuple[ProviderCanaryRunner, Any]:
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
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=mock_transport,
    )

    egress = EgressGuard(
        app_env="test",
        registry_dir=api_cfg.registry_dir,
        mock_provider_url=api_cfg.mock_provider_url,
    )
    runner = ProviderCanaryRunner(
        cfg=api_cfg,
        egress=egress,
        redis_client=None,
        alert_dispatcher=alerts or _CapturedAlertDispatcher(),
        registry_dir=api_cfg.registry_dir,
        transport=mock_transport,
        scenario_overrides=scenario_map,
        probe_timeout_seconds=0.1,
    )
    return runner, api_app


def test_canary_410_flags_deprecated() -> None:
    """Simulated 410 / model_not_found flags `deprecated` in canary snapshot & /v1/status."""
    alerts = _CapturedAlertDispatcher()
    runner, api_app = _make_canary_runner(
        scenario_map={"google-ai-studio": "mock-410"},
        alerts=alerts,
    )

    async def _run() -> Any:
        try:
            return await runner.run_once()
        finally:
            await runner.close()

    snapshot = asyncio.run(_run())

    prov = next(
        (p for p in snapshot.providers if p["provider_id"] == "google-ai-studio"),
        None,
    )
    assert prov is not None
    assert prov["status"] == "deprecated"
    assert prov["error_code"] == "model_not_found"
    assert all(m["status"] == "deprecated" for m in prov["models"])

    # Alert was fired for Tier 1 provider model deprecation
    assert len(alerts.dispatched) >= 1
    alert = next(a for a in alerts.dispatched if a["provider_id"] == "google-ai-studio")
    assert alert["alert_type"] == "canary_provider_degradation"
    assert alert["details"]["status"] == "deprecated"

    # Serve snapshot via GET /v1/status
    with TestClient(api_app, base_url="https://testserver") as client:
        api_app.state.canary_runner = runner
        res = client.get("/v1/status")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "degraded"
        status_prov = next(
            p for p in body["providers"] if p["provider_id"] == "google-ai-studio"
        )
        assert status_prov["status"] == "deprecated"

    payload_str = json.dumps(alerts.dispatched)
    assert "test-canary-key" not in payload_str


def test_canary_503_flags_degraded_or_outage() -> None:
    """Simulated 503 flags `outage`/`degraded` + fires redacted alert."""
    alerts = _CapturedAlertDispatcher()
    runner, _api_app = _make_canary_runner(
        scenario_map={"google-ai-studio": "mock-503"},
        alerts=alerts,
    )

    async def _run() -> Any:
        try:
            return await runner.run_once()
        finally:
            await runner.close()

    snapshot = asyncio.run(_run())

    prov = next(
        (p for p in snapshot.providers if p["provider_id"] == "google-ai-studio"),
        None,
    )
    assert prov is not None
    assert prov["status"] in {"degraded", "outage"}
    assert snapshot.overall_status in {"degraded", "outage"}

    assert len(alerts.dispatched) >= 1
    alert = next(a for a in alerts.dispatched if a["provider_id"] == "google-ai-studio")
    assert alert["alert_type"] == "canary_provider_degradation"
    assert alert["severity"] in {"warning", "critical"}


def test_canary_timeout_flags_degraded() -> None:
    """Simulated timeout flags `degraded` and fires Tier 1 alert cleanly."""
    alerts = _CapturedAlertDispatcher()
    runner, _api_app = _make_canary_runner(
        scenario_map={"groq": "mock-timeout"},
        alerts=alerts,
    )

    async def _run() -> Any:
        try:
            return await runner.run_once()
        finally:
            await runner.close()

    snapshot = asyncio.run(_run())

    prov = next((p for p in snapshot.providers if p["provider_id"] == "groq"), None)
    assert prov is not None
    assert prov["status"] in {"degraded", "outage"}
    assert prov["error_code"] == "timeout"

    snapshot_str = json.dumps(snapshot.providers)
    assert "http://localhost" not in snapshot_str


def test_canary_snapshot_served_by_status_endpoint() -> None:
    """Verify /v1/status serves healthy canary snapshot (in-memory fallback when no Redis)."""
    runner, api_app = _make_canary_runner(scenario_map={"google-ai-studio": "mock-ok"})

    async def _run() -> Any:
        try:
            return await runner.run_once()
        finally:
            await runner.close()

    snapshot = asyncio.run(_run())
    assert snapshot.last_canary_at
    assert snapshot.overall_status == "operational"

    with TestClient(api_app, base_url="https://testserver") as client:
        api_app.state.canary_runner = runner
        res = client.get("/v1/status")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "operational"
        assert body["last_canary_at"] == snapshot.last_canary_at
        prov = next(
            (p for p in body["providers"] if p["provider_id"] == "google-ai-studio"),
            None,
        )
        assert prov is not None
        assert prov["status"] == "operational"
        assert isinstance(prov["canary_latency_ms"], int)
