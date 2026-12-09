"""Ops & Telemetry routes matching docs/openapi/v1.yaml.

Endpoints:
  GET /v1/status            — public Hub status + per-provider/model health (zero secrets)
  GET /v1/quota/summary     — authenticated user's own key health & tier breakdown
  GET /v1/ops/telemetry     — JSON telemetry snapshot (ops/admin only, 403 otherwise)
  GET /metrics              — Prometheus text-format metrics (ops/admin only, 403 otherwise)
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from ..auth.virtual_keys import GatewayPrincipal, compute_virtual_key_status
from ..core.config import GatewaySettings
from ..db.auth_repository import AuthRepository
from ..db.virtual_keys_repository import VirtualKeysRepository
from ..gateway.registry import ProviderMetadata
from ..gateway.router import ProviderHealthTracker
from ..telemetry import REGISTRY, AlertDispatcher
from ..workers.canary import ProviderCanaryRunner
from .deps import (
    get_cfg,
    get_chat_gateway_principal,
    get_provider_catalog,
    get_provider_health_tracker,
    get_repo,
    get_virtual_keys_repo,
)

logger = logging.getLogger("velqora.api.status")

router = APIRouter(tags=["Ops & Telemetry (Zone 3)"])


def _require_ops(principal: GatewayPrincipal, cfg: GatewaySettings) -> GatewayPrincipal:
    email_norm = principal.user.email.strip().lower()
    if not (principal.is_ops or email_norm in cfg.ops_admin_emails):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ops/admin privileges required",
        )
    return principal


def _iso_now() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# GET /v1/status — public Hub status + per-provider/model health
# ---------------------------------------------------------------------------


@router.get("/v1/status")
async def get_status(
    request: Request,
) -> dict[str, Any]:
    """Return public Hub status and per-provider/model health (zero secrets or internal hosts)."""
    providers: list[dict[str, Any]] = []
    overall = "operational"
    last_canary_at: str | None = None

    canary_snapshot: dict[str, Any] | None = None
    canary_runner: ProviderCanaryRunner | None = getattr(request.app.state, "canary_runner", None)
    if canary_runner is not None:
        canary_snapshot = await canary_runner.get_latest_snapshot()

    if canary_snapshot is None:
        try:
            redis_client = getattr(request.app.state, "redis_client", None)
            if redis_client is not None:
                import json

                raw = await redis_client.get("velqora:canary:snapshot")
                if raw:
                    canary_snapshot = json.loads(raw)
        except Exception:
            canary_snapshot = None

    if canary_snapshot:
        last_canary_at = canary_snapshot.get("last_canary_at")
        for prov in canary_snapshot.get("providers", []):
            raw_lat = prov.get("canary_latency_ms", prov.get("latency_ms"))
            lat_int = int(round(raw_lat)) if isinstance(raw_lat, (int, float)) else None
            sanitized_models = [
                {
                    "model_id": str(m.get("model_id", "")),
                    "status": str(m.get("status", "operational")),
                    "latency_ms": m.get("latency_ms"),
                    "checked_at": m.get("probed_at"),
                }
                for m in prov.get("models", [])
            ]
            providers.append(
                {
                    "provider_id": str(prov.get("provider_id", "")),
                    "tier": str(prov.get("tier", "")),
                    "status": str(prov.get("status", "operational")),
                    "canary_latency_ms": lat_int,
                    "latency_bucket": str(prov.get("latency_bucket", "normal")),
                    "models": sanitized_models,
                }
            )
            if prov.get("status") == "outage":
                overall = "outage"
            elif prov.get("status") in {"degraded", "deprecated"} and overall != "outage":
                overall = "degraded"
    else:
        catalog: dict[str, ProviderMetadata] = (
            getattr(request.app.state, "provider_catalog", {}) or {}
        )
        for provider_id, meta in catalog.items():
            providers.append(
                {
                    "provider_id": provider_id,
                    "tier": meta.tier,
                    "status": "operational",
                    "canary_latency_ms": None,
                    "latency_bucket": "fast",
                    "models": [
                        {
                            "model_id": str(m.get("model_id", "")),
                            "status": "operational",
                            "latency_ms": None,
                            "checked_at": None,
                        }
                        for m in meta.models
                        if bool(m.get("default_enabled", True))
                    ],
                }
            )

    return {
        "status": overall,
        "providers": providers,
        "last_canary_at": last_canary_at,
    }


# ---------------------------------------------------------------------------
# GET /v1/quota/summary — authenticated user's own key health & tier breakdown
# ---------------------------------------------------------------------------


@router.get("/v1/quota/summary")
async def get_quota_summary(
    principal: Annotated[GatewayPrincipal, Depends(get_chat_gateway_principal)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    health_tracker: Annotated[ProviderHealthTracker, Depends(get_provider_health_tracker)],
) -> dict[str, Any]:
    """Return strictly the authenticated user's own key health, cooldowns, tier breakdown,
    virtual key usage, and Paid Escalation state (WHERE user_id = :user_id).
    """
    user_id = principal.user.user_id
    key_metadata = await repo.list_key_metadata(user_id)

    active_keys = 0
    invalid_keys = 0
    cooling_down_keys = 0
    cooldown_timers: dict[str, dict[str, Any]] = {}
    tier_breakdown: dict[str, dict[str, int]] = {
        "tier_1": {
            "keys": 0,
            "active": 0,
            "cooling_down": 0,
            "invalid": 0,
            "requests_remaining": 0,
        },
        "tier_2": {
            "keys": 0,
            "active": 0,
            "cooling_down": 0,
            "invalid": 0,
            "requests_remaining": 0,
        },
        "tier_3": {
            "keys": 0,
            "active": 0,
            "cooling_down": 0,
            "invalid": 0,
            "requests_remaining": 0,
        },
        "tier_4": {
            "keys": 0,
            "active": 0,
            "cooling_down": 0,
            "invalid": 0,
            "requests_remaining": 0,
        },
    }

    now = datetime.now(UTC)
    for km in key_metadata:
        if km.status == "deleted":
            continue
        meta = catalog.get(km.provider_id)
        tier = meta.tier if meta is not None else "tier_2"
        bucket = tier_breakdown.get(tier)
        if bucket is not None:
            bucket["keys"] += 1

        if km.status == "active":
            active_keys += 1
            if bucket is not None:
                bucket["active"] += 1
                rpm = int(meta.rate_limits.get("rpm", 15) or 15) if meta is not None else 15
                bucket["requests_remaining"] += rpm

            health = await health_tracker.get_health(
                user_id=user_id,
                provider_id=km.provider_id,
            )
            if health.state in {"cooling_down", "circuit_open"} and health.retry_after_seconds > 0:
                cooling_down_keys += 1
                if bucket is not None:
                    bucket["cooling_down"] += 1
                until_dt = now + timedelta(seconds=health.retry_after_seconds)
                cooldown_timers[km.provider_id] = {
                    "state": health.state,
                    "remaining_seconds": health.retry_after_seconds,
                    "until": until_dt.isoformat(),
                }
        else:
            invalid_keys += 1
            if bucket is not None:
                bucket["invalid"] += 1

    vkeys = await vk_repo.list_virtual_keys(user_id)
    active_vkeys = 0
    expiring_soon_vkeys = 0
    used_today = 0
    soon_cutoff = now + timedelta(days=7)
    today_cutoff = now - timedelta(hours=24)
    for vk in vkeys:
        st = compute_virtual_key_status(vk, now=now)
        if st == "active":
            active_vkeys += 1
            if vk.expires_at is not None:
                exp_utc = (
                    vk.expires_at
                    if vk.expires_at.tzinfo is not None
                    else vk.expires_at.replace(tzinfo=UTC)
                )
                if exp_utc <= soon_cutoff:
                    expiring_soon_vkeys += 1
        if vk.last_used_at is not None:
            lu_utc = (
                vk.last_used_at
                if vk.last_used_at.tzinfo is not None
                else vk.last_used_at.replace(tzinfo=UTC)
            )
            if lu_utc >= today_cutoff:
                used_today += 1

    prefs = await vk_repo.get_routing_preferences(user_id)

    return {
        "user_id": user_id,
        "key_health": {
            "active_keys": active_keys,
            "cooling_down_keys": cooling_down_keys,
            "invalid_keys": invalid_keys,
            "revoked_keys": invalid_keys,
            "expiring_soon_keys": expiring_soon_vkeys,
        },
        "cooldown_timers": cooldown_timers,
        "tier_breakdown": tier_breakdown,
        "virtual_key_usage": {
            "total_virtual_keys": len(vkeys),
            "active_virtual_keys": active_vkeys,
            "requests_today": used_today,
        },
        "paid_escalation": {
            "enabled": prefs.allow_paid_escalation,
            "privacy_shield": prefs.privacy_shield,
            "tier": "tier_4" if prefs.allow_paid_escalation else "none",
            "expires_at": None,
        },
    }


# ---------------------------------------------------------------------------
# GET /v1/ops/telemetry — JSON telemetry snapshot (ops/admin only)
# ---------------------------------------------------------------------------


@router.get("/v1/ops/telemetry")
async def get_ops_telemetry(
    request: Request,
    principal: Annotated[GatewayPrincipal, Depends(get_chat_gateway_principal)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
) -> dict[str, Any]:
    """Return JSON telemetry snapshot. Requires ops/admin privileges (403 otherwise)."""
    _require_ops(principal, cfg)
    dispatcher: AlertDispatcher | None = getattr(request.app.state, "alert_dispatcher", None)
    active_alerts = dispatcher.list_active_alerts() if dispatcher is not None else []
    return {
        "metrics": REGISTRY.snapshot(),
        "active_alerts": active_alerts,
        "timestamp": _iso_now(),
    }


# ---------------------------------------------------------------------------
# GET /metrics — Prometheus text-format metrics (ops/admin only)
# ---------------------------------------------------------------------------


@router.get("/metrics")
async def get_metrics(
    principal: Annotated[GatewayPrincipal, Depends(get_chat_gateway_principal)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
) -> Response:
    """Return Prometheus text-format metrics. Requires ops/admin privileges (403 otherwise)."""
    _require_ops(principal, cfg)
    return Response(
        content=REGISTRY.prometheus_text(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
