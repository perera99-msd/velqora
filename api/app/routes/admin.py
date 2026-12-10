"""Admin abuse suspension and Key-Broker emergency kill-switch routes (Zone 3)."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.config import GatewaySettings
from ..core.kill_switch import KillSwitchStore
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from .deps import (
    AuthenticatedSession,
    get_broker_client,
    get_cfg,
    get_kill_switch_store,
    get_mfa_verified_session,
    get_repo,
)

logger = logging.getLogger("velqora.api.admin")

router = APIRouter(tags=["Admin Controls & Kill Switch (Zone 3)"])


class AdminUserSuspensionRequest(BaseModel):
    """Reason payload for suspending or unsuspending a user account."""

    reason: str = Field(min_length=1, max_length=500)


class KillSwitchUpdateRequest(BaseModel):
    """Toggle global or per-provider Key-Broker decrypt kill switch."""

    global_decrypt_disabled: bool = False
    disabled_providers: list[str] = Field(default_factory=list, max_length=64)
    reason: str = Field(min_length=1, max_length=500)


def _require_admin(auth: AuthenticatedSession, cfg: GatewaySettings) -> AuthenticatedSession:
    email_norm = auth.user.email.strip().lower()
    if not (auth.user.is_ops or email_norm in cfg.ops_admin_emails):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "ADMIN_REQUIRED",
                "message": "Ops/admin privileges required",
            },
        )
    return auth


def _req_id(x_request_id: str | None) -> str:
    return redact_string(x_request_id) if x_request_id else str(uuid.uuid4())


@router.post("/v1/admin/users/{user_id}/suspend")
async def suspend_user(
    user_id: str,
    body: AdminUserSuspensionRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Immediately suspend a user account and revoke all active sessions (ops/admin only)."""
    _require_admin(auth, cfg)
    try:
        normalized_uid = str(uuid.UUID(user_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        ) from exc

    updated = await repo.set_user_active(user_id=normalized_uid, is_active=False)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    revoked = await repo.revoke_all_sessions(normalized_uid)
    safe_reason = redact_string(body.reason.strip())
    req_id = _req_id(x_request_id)
    logger.warning(
        "ADMIN_AUDIT action=suspend_user target_user_id=%s revoked_sessions=%d "
        "reason=%s request_id=%s",
        normalized_uid,
        revoked,
        safe_reason,
        req_id,
    )
    return {
        "user_id": normalized_uid,
        "is_active": False,
        "suspended": True,
        "revoked_sessions": revoked,
        "reason": safe_reason,
        "updated_at": datetime.now(UTC).isoformat(),
    }


@router.post("/v1/admin/users/{user_id}/unsuspend")
async def unsuspend_user(
    user_id: str,
    body: AdminUserSuspensionRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Restore a previously suspended user account (ops/admin only)."""
    _require_admin(auth, cfg)
    try:
        normalized_uid = str(uuid.UUID(user_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        ) from exc

    updated = await repo.set_user_active(user_id=normalized_uid, is_active=True)
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    safe_reason = redact_string(body.reason.strip())
    req_id = _req_id(x_request_id)
    logger.info(
        "ADMIN_AUDIT action=unsuspend_user target_user_id=%s reason=%s request_id=%s",
        normalized_uid,
        safe_reason,
        req_id,
    )
    return {
        "user_id": normalized_uid,
        "is_active": True,
        "suspended": False,
        "revoked_sessions": 0,
        "reason": safe_reason,
        "updated_at": datetime.now(UTC).isoformat(),
    }


@router.get("/v1/admin/kill-switch")
async def get_kill_switch_state(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    kill_switch_store: Annotated[KillSwitchStore, Depends(get_kill_switch_store)],
) -> dict[str, Any]:
    """Read current global and per-provider Key-Broker kill-switch state (ops/admin only)."""
    _require_admin(auth, cfg)
    state = await kill_switch_store.get_state()
    return state.to_dict()


@router.post("/v1/admin/kill-switch")
async def update_kill_switch_state(
    body: KillSwitchUpdateRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    kill_switch_store: Annotated[KillSwitchStore, Depends(get_kill_switch_store)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Toggle emergency global or per-provider Key-Broker decrypt kill switch (ops/admin only)."""
    _require_admin(auth, cfg)
    req_id = _req_id(x_request_id)
    safe_reason = redact_string(body.reason.strip())

    state = await kill_switch_store.set_state(
        global_decrypt_disabled=body.global_decrypt_disabled,
        disabled_providers=body.disabled_providers,
        reason=safe_reason,
    )
    try:
        await broker.set_kill_switch(
            global_decrypt_disabled=state.global_decrypt_disabled,
            disabled_providers=list(state.disabled_providers),
            reason=state.reason,
            request_id=req_id,
        )
    except BrokerClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "BROKER_KILL_SWITCH_SYNC_FAILED",
                "message": "Failed to propagate kill-switch state to Key Broker",
            },
        ) from exc

    logger.warning(
        "ADMIN_AUDIT action=kill_switch_update global=%s disabled_providers=%s "
        "reason=%s request_id=%s",
        state.global_decrypt_disabled,
        list(state.disabled_providers),
        state.reason,
        req_id,
    )
    return state.to_dict()
