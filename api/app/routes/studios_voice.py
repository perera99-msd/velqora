"""Voice & Audio Studio API: Quarantined-Gated STT + Summary & Multilingual TTS (Zone 3)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.media_repository import MediaRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.multimodal import MultimodalStudioExecutor
from ..gateway.registry import ProviderMetadata
from ..gateway.router import (
    ModelCompatibilityError,
    UserActiveKey,
    evaluate_tier1_workspace_gate,
)
from ..storage.r2_client import DEFAULT_SIGNED_URL_TTL_SECONDS, R2StorageClient
from .deps import (
    AuthenticatedSession,
    get_cfg,
    get_chat_executor,
    get_media_repo,
    get_mfa_verified_session,
    get_multimodal_executor,
    get_provider_catalog,
    get_r2_storage,
    get_repo,
)

router = APIRouter(prefix="/v1/studios/voice", tags=["Multimodal Studios (Zone 3)"])

GENERATED_AUDIO_TTL_DAYS = 14

STT_SUMMARY_SYSTEM_PROMPT = (
    "You are VELQORA's executive audio analyst. Given a speech transcript, respond strictly as a "
    'JSON object with keys "summary" (concise 1-2 sentence summary) and "action_items" '
    "(array of 1-5 concrete action item strings)."
)


class VoiceSttRequest(BaseModel):
    asset_id: str = Field(min_length=1, max_length=64)
    language: str | None = Field(default=None, max_length=32)
    summarize: bool = True
    model_id: str = Field(default="auto", min_length=1, max_length=128)
    privacy_shield: bool = False


class VoiceTtsRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    voice_id: str = Field(default="en-alloy", min_length=1, max_length=64)
    format: Literal["mp3", "wav"] = "mp3"
    model_id: str = Field(default="auto", min_length=1, max_length=128)
    thread_id: str | None = None
    privacy_shield: bool = False


def _req_id(x_request_id: str | None) -> str:
    return redact_string(x_request_id) if x_request_id else str(uuid.uuid4())


def _parse_mock_scenarios(
    cfg: GatewaySettings,
    header_value: str | None,
) -> dict[str, str] | None:
    if cfg.app_env not in {"local", "test"} or not header_value:
        return None
    try:
        parsed = json.loads(header_value)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(k): str(v) for k, v in parsed.items()}


def _compat_error(exc: ModelCompatibilityError, req_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "missing_capabilities": exc.missing_capabilities,
                "compatible_models": exc.compatible_models,
                "auto_mode_available": exc.auto_mode_available,
                "request_id": req_id,
            }
        },
    )


def _exhausted_error(exc: ChatExecutionExhaustedError, req_id: str) -> JSONResponse:
    headers = (
        {"Retry-After": str(exc.retry_after_seconds)}
        if exc.retry_after_seconds is not None
        else None
    )
    return JSONResponse(
        status_code=exc.status_code,
        headers=headers,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "request_id": req_id,
            }
        },
    )


async def _load_keys_and_check_gate(
    *,
    user_id: str,
    repo: AuthRepository,
    catalog: dict[str, ProviderMetadata],
    req_id: str,
) -> tuple[list[UserActiveKey], JSONResponse | None]:
    rows = await repo.list_key_metadata(user_id)
    keys = [
        UserActiveKey(key_id=r.key_id, provider_id=r.provider_id, status=r.status) for r in rows
    ]
    gate = evaluate_tier1_workspace_gate(keys, catalog)
    if not gate.allowed:
        return keys, JSONResponse(
            status_code=403,
            content={
                "error": {
                    "code": "onboarding_incomplete",
                    "message": (
                        "Connect at least 2 of 3 Mandatory Starter (Tier 1) provider keys "
                        "to unlock multimodal studios."
                    ),
                    "required_tier1_keys": gate.required_tier1_count,
                    "active_tier1_keys": gate.active_tier1_count,
                    "request_id": req_id,
                }
            },
        )
    return keys, None


def _parse_summary_and_actions(raw_content: str, transcript: str) -> tuple[str, list[str]]:
    """Extract structured summary + action items from LLM JSON output or deterministic fallback."""
    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            summary_val = str(parsed.get("summary") or "").strip()
            actions_raw = parsed.get("action_items")
            actions = (
                [redact_string(str(a).strip()) for a in actions_raw if str(a).strip()]
                if isinstance(actions_raw, list)
                else []
            )
            if summary_val:
                return redact_string(summary_val), actions or [
                    "Review transcript highlights and confirm next steps."
                ]
    except ValueError:
        pass

    snippet = transcript[:180].rstrip(".")
    fallback_summary = redact_string(f"Transcript summary: {snippet}.")
    fallback_actions = [
        redact_string(f"Follow up on key discussion points from: {transcript[:90].strip()}"),
    ]
    return fallback_summary, fallback_actions


@router.post("/stt")
async def transcribe_voice_asset(
    body: VoiceSttRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    multimodal: Annotated[MultimodalStudioExecutor, Depends(get_multimodal_executor)],
    chat_executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Verify clean ClamAV status on owned audio asset, run STT failover, and summarize."""
    req_id = _req_id(x_request_id)
    user_keys, gate_err = await _load_keys_and_check_gate(
        user_id=auth.user.user_id,
        repo=repo,
        catalog=catalog,
        req_id=req_id,
    )
    if gate_err is not None:
        return gate_err

    # Invariant #3: Quarantined Input Gate for STT — check user_id ownership + scan_status
    # BEFORE ever reading object bytes from R2!
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=body.asset_id)
    if asset is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "ASSET_NOT_FOUND",
                    "message": "Uploaded audio asset not found",
                    "request_id": req_id,
                }
            },
        )
    if asset.scan_status == "pending_scan":
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "SCAN_PENDING",
                    "message": "Audio upload is still pending ClamAV malware verification",
                    "scan_status": asset.scan_status,
                    "request_id": req_id,
                }
            },
        )
    if asset.scan_status == "deleted":
        return JSONResponse(
            status_code=410,
            content={
                "error": {
                    "code": "ASSET_DELETED",
                    "message": "Audio asset has been deleted",
                    "request_id": req_id,
                }
            },
        )
    if asset.scan_status != "clean":
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "ASSET_QUARANTINED",
                    "message": "Audio upload failed malware verification and cannot be transcribed",
                    "scan_status": asset.scan_status,
                    "request_id": req_id,
                }
            },
        )
    if not asset.mime_type.startswith("audio/"):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "UNSUPPORTED_AUDIO_ASSET",
                    "message": "Voice STT requires an uploaded audio/* media asset",
                    "request_id": req_id,
                }
            },
        )

    audio_bytes = await r2_storage.get_object_bytes(object_key=asset.object_key)
    if audio_bytes is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "AUDIO_OBJECT_MISSING",
                    "message": "Audio object bytes are unavailable in private storage",
                    "request_id": req_id,
                }
            },
        )

    scenarios = _parse_mock_scenarios(cfg, x_mock_provider_scenarios)
    try:
        stt_res = await multimodal.transcribe_audio(
            user_id=auth.user.user_id,
            audio_bytes=audio_bytes,
            filename=asset.original_filename,
            mime_type=asset.mime_type,
            language=body.language,
            requested_model=body.model_id,
            active_keys=user_keys,
            request_id=req_id,
            privacy_shield=body.privacy_shield,
            mock_scenarios=scenarios,
        )
    except ModelCompatibilityError as exc:
        return _compat_error(exc, req_id)
    except ChatExecutionExhaustedError as exc:
        return _exhausted_error(exc, req_id)

    summary_text: str | None = None
    action_items: list[str] = []
    summary_provider_id: str | None = None
    summary_model_id: str | None = None

    if body.summarize:
        try:
            llm_res = await chat_executor.execute_completion(
                user_id=auth.user.user_id,
                user_keys=user_keys,
                model="auto",
                messages=[
                    ChatMessage(role="system", content=STT_SUMMARY_SYSTEM_PROMPT),
                    ChatMessage(role="user", content=f"Transcript:\n{stt_res.transcript}"),
                ],
                agent_mode="general",
                privacy_shield=body.privacy_shield,
                temperature=0.2,
                max_tokens=400,
                request_id=req_id,
                mock_scenarios=scenarios,
            )
            summary_text, action_items = _parse_summary_and_actions(
                llm_res.completion.content,
                stt_res.transcript,
            )
            summary_provider_id = llm_res.meta.provider_id
            summary_model_id = llm_res.meta.model_id
        except ChatExecutionExhaustedError:
            summary_text, action_items = _parse_summary_and_actions("", stt_res.transcript)

    # Persist clean transcript metadata & artifact in private R2 + app.media_assets
    transcript_asset_id = str(uuid.uuid4())
    transcript_doc: dict[str, Any] = {
        "source_asset_id": asset.asset_id,
        "transcript": stt_res.transcript,
        "summary": summary_text,
        "action_items": action_items,
        "language": body.language,
    }
    transcript_bytes = json.dumps(transcript_doc, ensure_ascii=False).encode("utf-8")
    transcript_filename = f"velqora-transcript-{transcript_asset_id[:8]}.json"
    t_key = await r2_storage.put_private_user_object(
        user_id=auth.user.user_id,
        asset_id=transcript_asset_id,
        filename=transcript_filename,
        data=transcript_bytes,
        content_type="application/json",
    )
    await media_repo.create_asset(
        asset_id=transcript_asset_id,
        user_id=auth.user.user_id,
        thread_id=asset.thread_id,
        studio_type="audio_stt",
        direction="generated",
        object_key=t_key,
        original_filename=transcript_filename,
        mime_type="application/json",
        byte_size=len(transcript_bytes),
        sha256_hex=hashlib.sha256(transcript_bytes).hexdigest(),
        scan_status="clean",
        provider_id=stt_res.meta.provider_id,
        model_id=stt_res.meta.model_id,
        prompt_summary=redact_string((summary_text or stt_res.transcript)[:300]),
        expires_at=datetime.now(UTC) + timedelta(days=GENERATED_AUDIO_TTL_DAYS),
    )

    return JSONResponse(
        status_code=200,
        content={
            "asset_id": asset.asset_id,
            "transcript_asset_id": transcript_asset_id,
            "transcript": stt_res.transcript,
            "summary": summary_text,
            "action_items": action_items,
            "language": body.language,
            "provider_id": stt_res.meta.provider_id,
            "model_id": stt_res.meta.model_id,
            "summary_provider_id": summary_provider_id,
            "summary_model_id": summary_model_id,
            "velqora_meta": stt_res.meta.to_dict(),
        },
    )


@router.post("/tts", status_code=201)
async def synthesize_voice_tts(
    body: VoiceTtsRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    multimodal: Annotated[MultimodalStudioExecutor, Depends(get_multimodal_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Synthesize MP3/WAV across English & Indic/multilingual `tts` providers into private R2."""
    req_id = _req_id(x_request_id)
    user_keys, gate_err = await _load_keys_and_check_gate(
        user_id=auth.user.user_id,
        repo=repo,
        catalog=catalog,
        req_id=req_id,
    )
    if gate_err is not None:
        return gate_err

    try:
        tts_res = await multimodal.synthesize_speech(
            user_id=auth.user.user_id,
            text=body.text,
            voice_id=body.voice_id,
            output_format=body.format,
            requested_model=body.model_id,
            active_keys=user_keys,
            request_id=req_id,
            privacy_shield=body.privacy_shield,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except ModelCompatibilityError as exc:
        return _compat_error(exc, req_id)
    except ChatExecutionExhaustedError as exc:
        return _exhausted_error(exc, req_id)

    asset_id = str(uuid.uuid4())
    filename = f"velqora-tts-{asset_id[:8]}.{body.format}"
    object_key = await r2_storage.put_private_user_object(
        user_id=auth.user.user_id,
        asset_id=asset_id,
        filename=filename,
        data=tts_res.data,
        content_type=tts_res.mime_type,
    )
    asset = await media_repo.create_asset(
        asset_id=asset_id,
        user_id=auth.user.user_id,
        thread_id=body.thread_id,
        studio_type="audio_tts",
        direction="generated",
        object_key=object_key,
        original_filename=filename,
        mime_type=tts_res.mime_type,
        byte_size=len(tts_res.data),
        sha256_hex=hashlib.sha256(tts_res.data).hexdigest(),
        scan_status="clean",
        provider_id=tts_res.meta.provider_id,
        model_id=tts_res.meta.model_id,
        prompt_summary=redact_string(body.text.strip()[:300]),
        expires_at=datetime.now(UTC) + timedelta(days=GENERATED_AUDIO_TTL_DAYS),
    )
    signed_url, ttl_sec, expires_at = await r2_storage.generate_presigned_get_url(
        object_key=asset.object_key,
        expires_in=DEFAULT_SIGNED_URL_TTL_SECONDS,
        content_type=asset.mime_type,
    )
    return JSONResponse(
        status_code=201,
        content={
            "asset_id": asset.asset_id,
            "asset": asset.to_public_dict(),
            "download_url": signed_url,
            "expires_in_seconds": ttl_sec,
            "expires_at": expires_at.isoformat(),
            "format": body.format,
            "voice_id": body.voice_id,
            "provider_id": tts_res.meta.provider_id,
            "model_id": tts_res.meta.model_id,
            "velqora_meta": tts_res.meta.to_dict(),
        },
    )
