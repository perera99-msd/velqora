"""Write-only Key Vault Gateway routes backed by vault.key_metadata and Zone 4 Key Broker."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.email import EmailProvider, send_security_alert
from ..core.passwords import constant_time_equal
from ..db.auth_repository import AuthRepository, ReauthGrantRecord
from .deps import (
    AuthenticatedSession,
    get_broker_client,
    get_email_provider,
    get_mfa_verified_session,
    get_repo,
    require_recent_reauth,
)

router = APIRouter(prefix="/v1/keys", tags=["Key Vault Gateway"])

SHRED_CONFIRMATION_PHRASE = "DELETE ALL MY KEYS"


class CreateKeyBody(BaseModel):
    provider_id: str = Field(min_length=1, max_length=64)
    label: str | None = Field(default=None, max_length=64)
    api_key: str = Field(min_length=8)


class ReplaceKeyBody(BaseModel):
    api_key: str = Field(min_length=8)


class ShredAllBody(BaseModel):
    confirmation: str = Field(min_length=1)


def _req_id(x_request_id: str | None) -> str:
    return x_request_id or str(uuid.uuid4())


@router.get("")
async def list_keys(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
) -> dict[str, Any]:
    """Read masked key metadata exclusively from vault.key_metadata (zero plaintext)."""
    rows = await repo.list_key_metadata(auth.user.user_id)
    return {
        "keys": [
            {
                "key_id": r.key_id,
                "provider_id": r.provider_id,
                "masked_preview": r.masked_preview,
                "fingerprint": r.fingerprint,
                "status": r.status,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("", status_code=201)
async def store_key(
    body: CreateKeyBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    grant: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    del grant
    req_id = _req_id(x_request_id)
    try:
        stored = await broker.store_key(
            user_id=auth.user.user_id,
            provider_id=body.provider_id.strip(),
            plaintext=body.api_key,
            request_id=req_id,
        )
    except BrokerClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="Provider API key added",
        detail=(
            f"A new API key for provider '{body.provider_id}' "
            f"(ending {stored['masked_preview']}) was stored in your Key Vault."
        ),
    )
    return JSONResponse(
        status_code=201,
        content={
            "key_id": stored["key_id"],
            "provider_id": body.provider_id.strip(),
            "masked_preview": stored["masked_preview"],
            "fingerprint": stored["fingerprint"],
            "status": "active",
            "key_version": stored["key_version"],
            "dek_version": stored["dek_version"],
            "created_at": datetime.now(UTC).isoformat(),
        },
    )


@router.put("/{key_id}")
async def replace_key(
    key_id: uuid.UUID,
    body: ReplaceKeyBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    grant: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    del grant
    req_id = _req_id(x_request_id)
    existing = await repo.list_key_metadata(auth.user.user_id)
    match = next((r for r in existing if r.key_id == str(key_id)), None)
    try:
        replaced = await broker.replace_key(
            user_id=auth.user.user_id,
            key_id=str(key_id),
            plaintext=body.api_key,
            request_id=req_id,
        )
    except BrokerClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="Provider API key replaced",
        detail=(
            f"Your API key {key_id} was rotated to a new key ending {replaced['masked_preview']}."
        ),
    )
    return {
        "key_id": replaced["key_id"],
        "provider_id": match.provider_id if match else "unknown",
        "masked_preview": replaced["masked_preview"],
        "fingerprint": replaced["fingerprint"],
        "status": "active",
        "key_version": replaced["key_version"],
        "dek_version": replaced["dek_version"],
        "created_at": match.created_at.isoformat() if match else datetime.now(UTC).isoformat(),
    }


@router.delete("/{key_id}")
async def delete_key(
    key_id: uuid.UUID,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    grant: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    del grant
    req_id = _req_id(x_request_id)
    try:
        res = await broker.delete_key(
            user_id=auth.user.user_id,
            key_id=str(key_id),
            request_id=req_id,
        )
    except BrokerClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="Provider API key deleted",
        detail=f"Key {key_id} was removed from your VELQORA Key Vault.",
    )
    return {"key_id": res["key_id"], "deleted": bool(res["deleted"])}


@router.delete("")
async def shred_all_keys(
    body: ShredAllBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    grant: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    email_provider: Annotated[EmailProvider, Depends(get_email_provider)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Crypto-shred all keys and the user's DEK (requires explicit typed confirmation)."""
    del grant
    if not constant_time_equal(body.confirmation.strip(), SHRED_CONFIRMATION_PHRASE):
        raise HTTPException(
            status_code=422,
            detail="Typed confirmation phrase mismatch",
        )
    req_id = _req_id(x_request_id)
    try:
        res = await broker.shred_user(user_id=auth.user.user_id, request_id=req_id)
    except BrokerClientError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    await send_security_alert(
        email_provider,
        to_email=auth.user.email,
        event_title="All Key Vault keys crypto-shredded",
        detail=(
            "Your encryption key (DEK) and all stored provider API keys "
            "have been permanently destroyed."
        ),
    )
    return {
        "shredded": bool(res["shredded"]),
        "deleted_keys_count": int(res["deleted_keys_count"]),
    }
