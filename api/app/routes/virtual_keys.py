"""Hub Virtual API Keys (/v1/virtual-keys) and Routing Preferences (/v1/settings/routing)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth.virtual_keys import (
    VALID_VIRTUAL_KEY_SCOPES,
    compute_virtual_key_status,
    generate_virtual_key,
)
from ..db.auth_repository import ReauthGrantRecord
from ..db.virtual_keys_repository import VirtualKeyRecord, VirtualKeysRepository
from ..gateway.router import AGENT_MODE_ALIASES, AGENT_MODE_PROFILES
from .deps import (
    AuthenticatedSession,
    get_mfa_verified_session,
    get_virtual_keys_repo,
    require_recent_reauth,
)

router = APIRouter(tags=["Virtual Gateway Keys & Routing Settings (Zone 3)"])


class VirtualKeyCreateRequest(BaseModel):
    """Payload to mint a new scoped Hub Virtual API Key (uah_...)."""

    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(
        default_factory=lambda: ["chat.completions", "models.read"],
        min_length=1,
        max_length=10,
    )
    allowed_agent_modes: list[str] | None = Field(default=None, max_length=16)
    rpm_limit: int = Field(default=60, ge=1, le=6000)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)
    expires_at: datetime | None = None


class RoutingSettingsPatchRequest(BaseModel):
    """Payload to update per-user routing preferences."""

    allow_paid_escalation: bool | None = None
    privacy_shield: bool | None = None


def _iso_or_none(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.isoformat()


def _serialize_virtual_key_summary(rec: VirtualKeyRecord) -> dict[str, Any]:
    """Serialize virtual key metadata (NEVER includes raw token or sha256_hash)."""
    return {
        "virtual_key_id": rec.virtual_key_id,
        "name": rec.name,
        "key_prefix": rec.key_prefix,
        "scopes": list(rec.scopes),
        "allowed_agent_modes": (
            list(rec.allowed_agent_modes) if rec.allowed_agent_modes is not None else None
        ),
        "rpm_limit": rec.rpm_limit,
        "expires_at": _iso_or_none(rec.expires_at),
        "last_used_at": _iso_or_none(rec.last_used_at),
        "revoked_at": _iso_or_none(rec.revoked_at),
        "status": compute_virtual_key_status(rec),
        "created_at": _iso_or_none(rec.created_at),
    }


def _validate_scopes(scopes: list[str]) -> tuple[str, ...]:
    cleaned: list[str] = []
    for raw in scopes:
        norm = raw.strip()
        if norm not in VALID_VIRTUAL_KEY_SCOPES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unsupported virtual key scope: {norm}",
            )
        if norm not in cleaned:
            cleaned.append(norm)
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="At least one virtual key scope is required",
        )
    return tuple(cleaned)


def _validate_agent_modes(modes: list[str] | None) -> tuple[str, ...] | None:
    if modes is None:
        return None
    cleaned: list[str] = []
    for raw in modes:
        norm = raw.strip().lower()
        canonical = AGENT_MODE_ALIASES.get(norm)
        if canonical is None or canonical not in AGENT_MODE_PROFILES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unsupported agent mode: {raw}",
            )
        if canonical not in cleaned:
            cleaned.append(canonical)
    return tuple(cleaned)


def _resolve_expires_at(
    *,
    expires_in_days: int | None,
    expires_at: datetime | None,
) -> datetime | None:
    now = datetime.now(UTC)
    if expires_at is not None:
        target = expires_at if expires_at.tzinfo is not None else expires_at.replace(tzinfo=UTC)
        if target <= now:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="expires_at must be in the future",
            )
        return target
    if expires_in_days is not None:
        return now + timedelta(days=expires_in_days)
    return None


@router.get("/v1/virtual-keys")
async def list_virtual_keys(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
) -> dict[str, Any]:
    """List user's Hub Virtual API Keys (metadata only; never returns raw tokens or hashes)."""
    rows = await vk_repo.list_virtual_keys(auth.user.user_id)
    return {"virtual_keys": [_serialize_virtual_key_summary(r) for r in rows]}


@router.post("/v1/virtual-keys", status_code=status.HTTP_201_CREATED)
async def create_virtual_key(
    body: VirtualKeyCreateRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    _reauth: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
) -> JSONResponse:
    """Mint a new scoped uah_... virtual key; returns raw token strictly once."""
    scopes = _validate_scopes(body.scopes)
    allowed_modes = _validate_agent_modes(body.allowed_agent_modes)
    expires_at = _resolve_expires_at(
        expires_in_days=body.expires_in_days,
        expires_at=body.expires_at,
    )

    raw_token, key_prefix, sha256_hash = generate_virtual_key()
    rec = await vk_repo.create_virtual_key(
        user_id=auth.user.user_id,
        name=body.name.strip(),
        key_prefix=key_prefix,
        sha256_hash=sha256_hash,
        scopes=scopes,
        allowed_agent_modes=allowed_modes,
        rpm_limit=body.rpm_limit,
        expires_at=expires_at,
    )
    payload = {
        "virtual_key_id": rec.virtual_key_id,
        "name": rec.name,
        "key_prefix": rec.key_prefix,
        "token": raw_token,
        "secret_shown_once": True,
        "scopes": list(rec.scopes),
        "allowed_agent_modes": (
            list(rec.allowed_agent_modes) if rec.allowed_agent_modes is not None else None
        ),
        "rpm_limit": rec.rpm_limit,
        "expires_at": _iso_or_none(rec.expires_at),
        "status": "active",
        "created_at": _iso_or_none(rec.created_at),
    }
    return JSONResponse(status_code=status.HTTP_201_CREATED, content=payload)


@router.delete("/v1/virtual-keys/{virtual_key_id}")
async def revoke_virtual_key(
    virtual_key_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    _reauth: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
) -> dict[str, Any]:
    """Revoke a virtual API key immediately (requires step-up re-auth; 404 cross-tenant)."""
    try:
        normalized_id = str(uuid.UUID(virtual_key_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Virtual API key not found",
        ) from exc

    revoked = await vk_repo.revoke_virtual_key(
        user_id=auth.user.user_id,
        virtual_key_id=normalized_id,
    )
    if revoked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Virtual API key not found",
        )
    return {
        "virtual_key_id": revoked.virtual_key_id,
        "status": "revoked",
        "revoked_at": _iso_or_none(revoked.revoked_at),
    }


@router.get("/v1/settings/routing")
async def get_routing_settings(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
) -> dict[str, Any]:
    """Return user's Zero-Burn Paid Escalation and Privacy Shield routing defaults."""
    prefs = await vk_repo.get_routing_preferences(auth.user.user_id)
    return {
        "allow_paid_escalation": prefs.allow_paid_escalation,
        "privacy_shield": prefs.privacy_shield,
        "updated_at": _iso_or_none(prefs.updated_at),
    }


@router.patch("/v1/settings/routing")
async def update_routing_settings(
    body: RoutingSettingsPatchRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
) -> dict[str, Any]:
    """Update user's Zero-Burn Paid Escalation and Privacy Shield routing preferences."""
    prefs = await vk_repo.update_routing_preferences(
        user_id=auth.user.user_id,
        allow_paid_escalation=body.allow_paid_escalation,
        privacy_shield=body.privacy_shield,
    )
    return {
        "allow_paid_escalation": prefs.allow_paid_escalation,
        "privacy_shield": prefs.privacy_shield,
        "updated_at": _iso_or_none(prefs.updated_at),
    }
