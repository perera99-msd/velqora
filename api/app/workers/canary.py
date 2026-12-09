"""Scheduled Provider Canary Worker (Zone 3).

ProviderCanaryRunner iterates over active models in registry/models.json, executes
lightweight synthetic health probes through EgressGuard (targeting mock-server in
local/test environments and never touching user vault keys), measures latency, and flags:

  - 410 / model_not_found → deprecated
  - 429 / 5xx / timeouts / high latency → degraded or outage

Latest canary snapshot is stored in Redis (with in-memory fallback) and served by
GET /v1/status. Triggers a redacted alert when a Tier 1–2 provider degrades or
deprecates a model.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..gateway.egress import EgressGuard
from ..gateway.registry import ProviderMetadata, get_provider_catalog_map
from ..telemetry import AlertDispatcher

logger = logging.getLogger("velqora.workers.canary")

CANARY_SNAPSHOT_KEY = "velqora:canary:snapshot"
CANARY_TTL_SECONDS = 300


def _latency_bucket(latency_ms: float | None, status: str) -> str:
    if status == "outage" or latency_ms is None:
        return "unavailable"
    if latency_ms < 300.0:
        return "fast"
    if latency_ms < 2000.0:
        return "normal"
    return "slow"


@dataclass
class CanaryProbeResult:
    """Result of a canary probe against one provider and its active models."""

    provider_id: str
    model_id: str
    tier: str
    status: str  # operational | degraded | outage | deprecated
    latency_ms: float | None
    latency_bucket: str
    error_code: str | None
    probed_at: str
    models: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class CanarySnapshot:
    """Full canary snapshot across all providers."""

    last_canary_at: str
    overall_status: str
    providers: list[dict[str, Any]] = field(default_factory=list)


class ProviderCanaryRunner:
    """Runs scheduled synthetic health probes against active registry models via EgressGuard."""

    def __init__(
        self,
        *,
        cfg: GatewaySettings,
        egress: EgressGuard,
        redis_client: Any | None = None,
        alert_dispatcher: AlertDispatcher | None = None,
        registry_dir: Path | str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        scenario_overrides: dict[str, str] | None = None,
        probe_timeout_seconds: float = 2.0,
    ) -> None:
        self._cfg = cfg
        self._egress = egress
        self._redis = redis_client
        self._alerts = alert_dispatcher or AlertDispatcher()
        self._registry_dir = Path(registry_dir) if isinstance(registry_dir, str) else registry_dir
        self._transport = transport
        self._scenario_overrides: dict[str, str] = dict(scenario_overrides or {})
        self._probe_timeout = max(0.05, probe_timeout_seconds)
        self._in_memory_snapshot: CanarySnapshot | None = None
        self._client: httpx.AsyncClient | None = None

    @property
    def in_memory_snapshot(self) -> CanarySnapshot | None:
        return self._in_memory_snapshot

    async def get_latest_snapshot(self) -> dict[str, Any] | None:
        """Return latest snapshot from Redis if available, falling back to in-memory snapshot."""
        if self._redis is not None:
            try:
                raw = await self._redis.get(CANARY_SNAPSHOT_KEY)
                if raw:
                    parsed: dict[str, Any] = json.loads(raw)
                    return parsed
            except Exception:
                logger.warning("Redis canary snapshot read failed; using in-memory fallback")
        if self._in_memory_snapshot is not None:
            return {
                "last_canary_at": self._in_memory_snapshot.last_canary_at,
                "overall_status": self._in_memory_snapshot.overall_status,
                "providers": list(self._in_memory_snapshot.providers),
            }
        return None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = self._egress.build_client(transport=self._transport)
        return self._client

    def _resolve_probe_url(self, provider_meta: ProviderMetadata) -> str:
        if self._egress.is_local_or_test:
            return f"{self._cfg.mock_provider_url.rstrip('/')}/v1/canary/probe"
        return f"{provider_meta.base_url.rstrip('/')}/models"

    async def _probe_single_model(
        self,
        *,
        provider_id: str,
        provider_meta: ProviderMetadata,
        model_id: str,
        scenario: str,
    ) -> tuple[str, float | None, str | None, str]:
        """Probe one active model through EgressGuard; return (status, latency_ms, err, ts)."""
        start = time.perf_counter()
        probed_at = datetime.now(UTC).isoformat()
        probe_url = self._resolve_probe_url(provider_meta)

        try:
            target = self._egress.validate_outbound_url(
                provider_id=provider_id,
                url=probe_url,
            )
        except Exception as exc:
            elapsed = round((time.perf_counter() - start) * 1000.0, 2)
            return "outage", elapsed, redact_string(exc.__class__.__name__), probed_at

        try:
            client = await self._get_client()
            headers = {
                "X-Mock-Canary-Scenario": scenario,
                "X-Canary-Model": model_id,
            }
            resp = await asyncio.wait_for(
                client.get(
                    target.url,
                    headers=headers,
                    timeout=self._probe_timeout,
                ),
                timeout=self._probe_timeout,
            )
            self._egress.assert_not_redirect(resp)
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)

            if resp.status_code == 200:
                if latency_ms >= self._cfg.canary_degraded_latency_ms:
                    return "degraded", latency_ms, "high_latency", probed_at
                return "operational", latency_ms, None, probed_at
            if resp.status_code == 410:
                return "deprecated", latency_ms, "model_not_found", probed_at
            if resp.status_code == 404:
                body_code = ""
                try:
                    body_code = str(resp.json().get("error", {}).get("code", ""))
                except Exception:
                    body_code = ""
                if body_code in {"model_not_found", "model_deprecated"}:
                    return "deprecated", latency_ms, "model_not_found", probed_at
                return "degraded", latency_ms, "http_404", probed_at
            if resp.status_code == 429:
                return "degraded", latency_ms, "rate_limit", probed_at
            if 500 <= resp.status_code < 600:
                return "outage", latency_ms, f"http_{resp.status_code}", probed_at
            return "degraded", latency_ms, f"http_{resp.status_code}", probed_at
        except (TimeoutError, httpx.TimeoutException):
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return "degraded", latency_ms, "timeout", probed_at
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return "outage", latency_ms, redact_string(exc.__class__.__name__), probed_at

    async def _probe_provider(
        self,
        provider_id: str,
        provider_meta: ProviderMetadata,
        scenario: str,
    ) -> CanaryProbeResult:
        """Probe active models for one provider and aggregate status & latency."""
        enabled_models = [
            str(m.get("model_id", "")).strip()
            for m in provider_meta.models
            if bool(m.get("default_enabled", True)) and str(m.get("model_id", "")).strip()
        ]
        if not enabled_models:
            enabled_models = ["<default>"]

        model_entries: list[dict[str, Any]] = []
        latencies: list[float] = []
        primary_error: str | None = None

        for mid in enabled_models:
            model_scenario = self._scenario_overrides.get(
                f"{provider_id}:{mid}",
                scenario,
            )
            st, lat, err, ts = await self._probe_single_model(
                provider_id=provider_id,
                provider_meta=provider_meta,
                model_id=mid,
                scenario=model_scenario,
            )
            if lat is not None:
                latencies.append(lat)
            if err and primary_error is None:
                primary_error = err
            model_entries.append(
                {
                    "model_id": mid,
                    "status": st,
                    "latency_ms": lat,
                    "error_code": err,
                    "probed_at": ts,
                }
            )

        statuses = {m["status"] for m in model_entries}
        if statuses == {"operational"}:
            agg_status = "operational"
        elif "deprecated" in statuses:
            agg_status = "deprecated"
        elif statuses == {"outage"}:
            agg_status = "outage"
        else:
            agg_status = "degraded"

        avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else None
        rep_model = next(
            (m["model_id"] for m in model_entries if m["status"] != "operational"),
            enabled_models[0],
        )
        return CanaryProbeResult(
            provider_id=provider_id,
            model_id=rep_model,
            tier=provider_meta.tier,
            status=agg_status,
            latency_ms=avg_lat,
            latency_bucket=_latency_bucket(avg_lat, agg_status),
            error_code=primary_error,
            probed_at=datetime.now(UTC).isoformat(),
            models=model_entries,
        )

    async def run_once(self) -> CanarySnapshot:
        """Execute one full canary sweep across all active providers and models."""
        catalog = get_provider_catalog_map(self._registry_dir)
        results: list[CanaryProbeResult] = []

        for provider_id, meta in catalog.items():
            scenario = self._scenario_overrides.get(provider_id, "mock-ok")
            results.append(await self._probe_provider(provider_id, meta, scenario))

        snapshot = self._build_snapshot(results)
        await self._persist_snapshot(snapshot)
        await self._evaluate_alerts(results)
        return snapshot

    def _build_snapshot(self, results: list[CanaryProbeResult]) -> CanarySnapshot:
        overall = "operational"
        providers: list[dict[str, Any]] = []
        for r in results:
            item = asdict(r)
            item["canary_latency_ms"] = (
                int(round(r.latency_ms)) if r.latency_ms is not None else None
            )
            providers.append(item)
            if r.status == "outage":
                overall = "outage"
            elif r.status in {"degraded", "deprecated"} and overall != "outage":
                overall = "degraded"
        return CanarySnapshot(
            last_canary_at=datetime.now(UTC).isoformat(),
            overall_status=overall,
            providers=providers,
        )

    async def _persist_snapshot(self, snapshot: CanarySnapshot) -> None:
        payload = {
            "last_canary_at": snapshot.last_canary_at,
            "overall_status": snapshot.overall_status,
            "providers": snapshot.providers,
        }
        self._in_memory_snapshot = CanarySnapshot(**payload)
        if self._redis is not None:
            try:
                await self._redis.set(
                    CANARY_SNAPSHOT_KEY,
                    json.dumps(payload),
                    ex=CANARY_TTL_SECONDS,
                )
            except Exception:
                logger.warning("Redis canary snapshot persist failed; using in-memory fallback")

    async def _evaluate_alerts(self, results: list[CanaryProbeResult]) -> None:
        """Fire redacted alerts when Tier 1–2 providers degrade or deprecate a model."""
        for r in results:
            if r.tier not in {"tier_1", "tier_2"}:
                continue
            if r.status in {"degraded", "outage", "deprecated"}:
                await self._alerts.dispatch_canary_degradation(
                    provider_id=r.provider_id,
                    model_id=r.model_id,
                    status=r.status,
                    reason=r.error_code or r.status,
                )

    async def run_periodic(
        self,
        *,
        interval_seconds: int = 21600,
        stop_event: asyncio.Event | None = None,
    ) -> None:
        """Background scheduled canary loop (6–12h cron cadence)."""
        wait_s = max(10, interval_seconds)
        while stop_event is None or not stop_event.is_set():
            try:
                await self.run_once()
            except Exception:
                logger.warning("Scheduled canary sweep encountered error", exc_info=True)
            if stop_event is not None:
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=wait_s)
                    break
                except TimeoutError:
                    continue
            else:
                await asyncio.sleep(wait_s)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None
