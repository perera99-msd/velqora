"""Validated Model & Provider Catalog endpoint (GET /v1/models)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request

from ..auth.virtual_keys import (
    VirtualKeyRateLimiter,
    authenticate_virtual_key_token,
    extract_bearer_token,
)
from ..core.config import GatewaySettings
from ..core.passwords import hash_token
from ..db.auth_repository import AuthRepository, KeyMetadataRecord
from ..db.virtual_keys_repository import VirtualKeysRepository
from ..gateway.registry import build_provider_terms, load_model_registry
from .deps import get_cfg, get_repo, get_virtual_key_rate_limiter, get_virtual_keys_repo

router = APIRouter(tags=["Model Registry & Catalog (Zone 3)"])


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


async def _resolve_optional_user_keys(
    request: Request,
    cfg: GatewaySettings,
    repo: AuthRepository,
    vk_repo: VirtualKeysRepository,
    vk_rate_limiter: VirtualKeyRateLimiter,
) -> dict[str, str]:
    """Return provider_id -> 'active' | 'invalid' for Bearer uah_... OR valid session cookie."""
    user_id: str | None = None
    bearer = extract_bearer_token(request)
    if bearer is not None:
        principal = await authenticate_virtual_key_token(
            raw_token=bearer,
            required_scope="models.read",
            auth_repo=repo,
            vk_repo=vk_repo,
            vk_rate_limiter=vk_rate_limiter,
        )
        user_id = principal.user.user_id
    else:
        raw_cookie = request.cookies.get(cfg.session_cookie_name)
        if not raw_cookie:
            return {}
        sess = await repo.get_session_by_hash(hash_token(raw_cookie))
        now = datetime.now(UTC)
        if (
            sess is None
            or sess.revoked_at is not None
            or _as_utc(sess.expires_at) <= now
            or (now - _as_utc(sess.last_seen_at)).total_seconds() > cfg.session_idle_timeout_seconds
        ):
            return {}
        user_id = sess.user_id

    rows: list[KeyMetadataRecord] = await repo.list_key_metadata(user_id)
    status_by_provider: dict[str, str] = {}
    for row in rows:
        if row.status == "deleted":
            continue
        existing = status_by_provider.get(row.provider_id)
        if existing != "active":
            status_by_provider[row.provider_id] = "active" if row.status == "active" else "invalid"
    return status_by_provider


@router.get("/v1/models")
async def list_models_catalog(
    request: Request,
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
    vk_rate_limiter: Annotated[VirtualKeyRateLimiter, Depends(get_virtual_key_rate_limiter)],
) -> dict[str, Any]:
    """Serve validated models, capabilities, terms, and user key availability flags."""
    catalog = load_model_registry(cfg.registry_dir)
    key_statuses = await _resolve_optional_user_keys(request, cfg, repo, vk_repo, vk_rate_limiter)

    providers_out: list[dict[str, Any]] = []
    models_out: list[dict[str, Any]] = []

    for prov in catalog.get("providers", []):
        pid = str(prov["provider_id"])
        pname = str(prov.get("display_name", pid))
        tier = str(prov.get("tier", "tier_2"))
        zero_key_pool = bool(prov.get("zero_key_pool", False))
        privacy = dict(prov.get("privacy_and_terms", {}))
        rate_limits = dict(prov.get("rate_limits", {}))
        provider_terms = build_provider_terms(privacy, rate_limits)

        key_status = key_statuses.get(pid, "none")
        has_key = key_status == "active" or zero_key_pool

        prov_models_out: list[dict[str, Any]] = []
        for mod in prov.get("models", []):
            item = {
                "model_id": str(mod["model_id"]),
                "display_name": str(mod.get("display_name", mod["model_id"])),
                "provider_id": pid,
                "provider_name": pname,
                "tier": tier,
                "capabilities": list(mod.get("capabilities", [])),
                "context_window": mod.get("context_window"),
                "default_enabled": bool(mod.get("default_enabled", True)),
                "user_has_key": has_key,
                "user_key_status": key_status,
                "privacy_and_terms": privacy,
                "provider_terms": provider_terms,
            }
            prov_models_out.append(item)
            models_out.append(item)

        providers_out.append(
            {
                "provider_id": pid,
                "display_name": pname,
                "tier": tier,
                "region": str(prov.get("region", "Global")),
                "adapter": str(prov.get("adapter", "openai_compat")),
                "zero_key_pool": zero_key_pool,
                "paid_only": bool(prov.get("paid_only", False)),
                "user_has_key": has_key,
                "user_key_status": key_status,
                "privacy_and_terms": privacy,
                "provider_terms": provider_terms,
                "rate_limits": rate_limits,
                "models": prov_models_out,
            }
        )

    return {
        "catalog_version": str(catalog.get("catalog_version", "")),
        "schema_version": str(catalog.get("schema_version", "")),
        "providers": providers_out,
        "models": models_out,
    }
