"""GDPR Data Export (ZIP) and Full Account Crypto-Shred Deletion (Trust Zone 3)."""

from __future__ import annotations

import hashlib
import io
import json
import logging
import uuid
import zipfile
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..auth.virtual_keys import compute_virtual_key_status
from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository, ReauthGrantRecord
from ..db.chat_repository import ChatRepository
from ..db.media_repository import MediaRepository
from ..db.rag_repository import RagRepository
from ..db.virtual_keys_repository import VirtualKeysRepository
from ..storage.r2_client import R2StorageClient
from .deps import (
    AuthenticatedSession,
    clear_session_cookies,
    get_broker_client,
    get_cfg,
    get_chat_repo,
    get_media_repo,
    get_mfa_verified_session,
    get_r2_storage,
    get_rag_repo,
    get_repo,
    get_virtual_keys_repo,
    require_recent_reauth,
)

logger = logging.getLogger("velqora.api.privacy")

router = APIRouter(tags=["GDPR & Account Privacy (Zone 3)"])

DELETE_CONFIRM_PHRASE = "DELETE MY ACCOUNT"


class AccountDeleteRequest(BaseModel):
    """Explicit confirmation payload for irreversible full account crypto-shred deletion."""

    confirm_phrase: str = Field(min_length=1, max_length=64)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).isoformat()
    return dt.isoformat()


def _req_id(x_request_id: str | None) -> str:
    return redact_string(x_request_id) if x_request_id else str(uuid.uuid4())


@router.post("/v1/account/export")
async def export_gdpr_account_archive(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    _reauth: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
    rag_repo: Annotated[RagRepository, Depends(get_rag_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> Response:
    """Assemble a zero-secret GDPR export ZIP strictly scoped to the authenticated user."""
    user_id = auth.user.user_id
    req_id = _req_id(x_request_id)
    now = datetime.now(UTC)

    # 1. Profile + routing preferences (NEVER password_hash, TOTP secrets, or session tokens)
    prefs = await vk_repo.get_routing_preferences(user_id)
    profile_doc: dict[str, Any] = {
        "exported_at": now.isoformat(),
        "user_id": user_id,
        "email": auth.user.email,
        "email_verified": auth.user.email_verified,
        "is_active": auth.user.is_active,
        "created_at": _iso(auth.user.created_at),
        "routing_preferences": {
            "allow_paid_escalation": prefs.allow_paid_escalation,
            "privacy_shield": prefs.privacy_shield,
            "updated_at": _iso(prefs.updated_at),
        },
    }

    # 2. Masked provider key metadata (NEVER plaintext keys, ciphertext, or wrapped DEKs)
    key_rows = await repo.list_key_metadata(user_id)
    keys_metadata_doc = [
        {
            "key_id": km.key_id,
            "provider_id": km.provider_id,
            "masked_preview": km.masked_preview,
            "fingerprint": km.fingerprint,
            "status": km.status,
            "created_at": _iso(km.created_at),
        }
        for km in key_rows
    ]

    # 3. Conversations: folders + threads + messages strictly scoped to user_id
    folders = await chat_repo.list_folders(user_id)
    threads, _total_threads = await chat_repo.list_threads(user_id=user_id, limit=200, offset=0)
    threads_out: list[dict[str, Any]] = []
    for thr in threads:
        msgs = await chat_repo.list_messages(user_id=user_id, thread_id=thr.thread_id)
        threads_out.append(
            {
                "thread_id": thr.thread_id,
                "folder_id": thr.folder_id,
                "title": thr.title,
                "agent_mode": thr.agent_mode,
                "pinned": thr.pinned,
                "created_at": _iso(thr.created_at),
                "updated_at": _iso(thr.updated_at),
                "messages": [
                    {
                        "message_id": m.message_id,
                        "parent_message_id": m.parent_message_id,
                        "role": m.role,
                        "content": m.content,
                        "status": m.status,
                        "provider_id": m.provider_id,
                        "model_id": m.model_id,
                        "created_at": _iso(m.created_at),
                    }
                    for m in msgs
                ],
            }
        )
    conversations_doc = {
        "folders": [
            {
                "folder_id": f.folder_id,
                "name": f.name,
                "sort_order": f.sort_order,
                "created_at": _iso(f.created_at),
            }
            for f in folders
        ],
        "threads": threads_out,
    }

    # 4. RAG document metadata
    rag_docs = await rag_repo.list_documents(user_id=user_id)
    documents_doc = [
        {
            "document_id": d.document_id,
            "asset_id": d.asset_id,
            "thread_id": d.thread_id,
            "title": d.title,
            "mime_type": d.mime_type,
            "page_count": d.page_count,
            "chunk_count": d.chunk_count,
            "embedding_provider": d.embedding_provider,
            "embedding_model": d.embedding_model,
            "status": d.status,
            "created_at": _iso(d.created_at),
        }
        for d in rag_docs
    ]

    # 5. Media asset metadata
    assets, _total_assets = await media_repo.list_assets(user_id=user_id, limit=100, offset=0)
    media_assets_doc = [
        {
            "asset_id": a.asset_id,
            "studio_type": a.studio_type,
            "direction": a.direction,
            "original_filename": a.original_filename,
            "mime_type": a.mime_type,
            "byte_size": a.byte_size,
            "scan_status": a.scan_status,
            "created_at": _iso(a.created_at),
            "expires_at": _iso(a.expires_at),
        }
        for a in assets
    ]

    # 6. Virtual key prefixes & metadata (NEVER raw uah_... tokens or SHA-256 hashes)
    vkeys = await vk_repo.list_virtual_keys(user_id)
    virtual_keys_doc = [
        {
            "virtual_key_id": vk.virtual_key_id,
            "name": vk.name,
            "key_prefix": vk.key_prefix,
            "scopes": list(vk.scopes),
            "allowed_agent_modes": (
                list(vk.allowed_agent_modes) if vk.allowed_agent_modes is not None else None
            ),
            "rpm_limit": vk.rpm_limit,
            "status": compute_virtual_key_status(vk, now=now),
            "created_at": _iso(vk.created_at),
            "last_used_at": _iso(vk.last_used_at),
            "expires_at": _iso(vk.expires_at),
            "revoked_at": _iso(vk.revoked_at),
        }
        for vk in vkeys
    ]

    # 7. Immutable Key Broker audit history (zero key material)
    audit_events: list[dict[str, Any]] = []
    try:
        audit_resp = await broker.list_user_audit(user_id=user_id, request_id=req_id)
        raw_events = audit_resp.get("events", [])
        if isinstance(raw_events, list):
            audit_events = [
                {
                    "event": str(ev.get("event", "")),
                    "key_id": ev.get("key_id"),
                    "actor": str(ev.get("actor", "")),
                    "request_id": redact_string(str(ev.get("request_id", ""))),
                    "ts": str(ev.get("ts", "")),
                }
                for ev in raw_events
                if isinstance(ev, dict)
            ]
    except BrokerClientError as exc:
        logger.warning("GDPR export audit fetch degraded code=%s", redact_string(exc.code))

    # Build deterministic in-memory ZIP archive
    buf = io.BytesIO()
    archive_files: tuple[tuple[str, Any], ...] = (
        ("profile.json", profile_doc),
        ("keys_metadata.json", keys_metadata_doc),
        ("conversations.json", conversations_doc),
        ("documents.json", documents_doc),
        ("media_assets.json", media_assets_doc),
        ("virtual_keys.json", virtual_keys_doc),
        ("audit_log.json", audit_events),
    )
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for filename, doc in archive_files:
            info = zipfile.ZipInfo(filename=filename, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=True))

    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="velqora-gdpr-export.zip"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/v1/account/delete")
async def delete_account_crypto_shred(
    body: AccountDeleteRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    _reauth: Annotated[ReauthGrantRecord, Depends(require_recent_reauth)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
    rag_repo: Annotated[RagRepository, Depends(get_rag_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    broker: Annotated[BrokerClient, Depends(get_broker_client)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Permanently delete user account via DEK crypto-shredding, R2 purge, and DB cascade."""
    if body.confirm_phrase.strip() != DELETE_CONFIRM_PHRASE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "INVALID_CONFIRMATION_PHRASE",
                "message": f"confirm_phrase must equal '{DELETE_CONFIRM_PHRASE}'",
            },
        )

    user_id = auth.user.user_id
    req_id = _req_id(x_request_id)

    # 1. Crypto-shred user's wrapped DEK & vault key rows in Zone 4 FIRST (fail closed!)
    try:
        shred_resp = await broker.crypto_shred_user(user_id=user_id, request_id=req_id)
    except BrokerClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "CRYPTO_SHRED_FAILED",
                "message": "Unable to complete vault crypto-shredding; account deletion aborted",
            },
        ) from exc

    shredded_keys_count = int(shred_resp.get("deleted_keys_count", 0))

    # 2. Purge all user objects in private R2 storage (users/{uid}/... & quarantine/{uid}/...)
    purged_r2 = await r2_storage.purge_user_objects(user_id=user_id)
    deleted_obj_keys = await media_repo.delete_all_user_assets(user_id=user_id)
    for obj_key in deleted_obj_keys:
        if await r2_storage.delete_object(object_key=obj_key):
            purged_r2 += 1

    # 3. Delete all tenant rows across PostgreSQL/InMemory & revoke all sessions
    await rag_repo.delete_all_user_documents(user_id=user_id)
    await chat_repo.delete_all_user_data(user_id=user_id)
    await vk_repo.delete_all_user_virtual_keys(user_id=user_id)
    revoked_sessions = await repo.revoke_all_sessions(user_id)
    await repo.delete_user_account(user_id)

    # 4. Emit immutable audit event with ZERO PII (pseudonymous SHA-256 prefix only)
    uid_digest = hashlib.sha256(user_id.encode("utf-8")).hexdigest()[:16]
    logger.info(
        "AUDIT event=crypto_shred_account user_digest=%s shredded_keys=%d "
        "purged_r2=%d revoked_sessions=%d request_id=%s",
        uid_digest,
        shredded_keys_count,
        purged_r2,
        revoked_sessions,
        req_id,
    )

    response = JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "deleted": True,
            "shredded_keys_count": shredded_keys_count,
            "purged_r2_objects": purged_r2,
            "revoked_sessions": revoked_sessions,
            "audit_event": "crypto_shred_account",
        },
    )
    clear_session_cookies(response=response, cfg=cfg)
    return response
