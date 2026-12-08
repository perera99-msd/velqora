"""Async Video Studio API: Idempotent Job Submission, Polling & Storyboard Fallback (Zone 3)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.media_repository import MediaRepository
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.multimodal import (
    ALIBABA_PROVIDER_ID,
    ALIBABA_RAW_NAMES,
    AlibabaTermsRequiredError,
    MultimodalStudioExecutor,
)
from ..gateway.registry import ProviderMetadata
from ..gateway.router import (
    ModelCompatibilityError,
    UserActiveKey,
    evaluate_tier1_workspace_gate,
)
from ..storage.r2_client import R2StorageClient
from ..workers.video_worker import (
    VideoJobRecord,
    VideoJobStore,
    build_video_job_response_dict,
    execute_storyboard_fallback,
)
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
    get_video_job_store,
)

router = APIRouter(prefix="/v1/studios/video", tags=["Multimodal Studios (Zone 3)"])


class VideoStudioJobCreateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    aspect_ratio: Literal["16:9", "9:16", "1:1"] = "16:9"
    duration_seconds: int = Field(default=5, ge=3, le=15)
    model_id: str = Field(default="auto", min_length=1, max_length=128)
    mode: Literal["auto", "video", "storyboard"] = "auto"
    fallback_to_storyboard: bool = True
    idempotency_key: str | None = Field(default=None, min_length=4, max_length=128)
    max_duration_seconds: int = Field(default=300, ge=5, le=900)
    allow_paid_escalation: bool = False
    privacy_shield: bool = False
    acknowledge_free_quota_terms: bool = False
    thread_id: str | None = None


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


def _alibaba_error(exc: AlibabaTermsRequiredError, req_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.code,
                "message": exc.message,
                "provider_id": ALIBABA_PROVIDER_ID,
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


@router.post("/jobs")
async def submit_video_studio_job(
    body: VideoStudioJobCreateRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    multimodal: Annotated[MultimodalStudioExecutor, Depends(get_multimodal_executor)],
    chat_executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    job_store: Annotated[VideoJobStore, Depends(get_video_job_store)],
    idempotency_key_header: Annotated[
        str | None,
        Header(alias="Idempotency-Key"),
    ] = None,
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Enqueue an idempotent async Video Studio job or execute 4-Frame Storyboard Fallback."""
    req_id = _req_id(x_request_id)
    idem_key = (idempotency_key_header or body.idempotency_key or "").strip()
    if len(idem_key) < 4 or len(idem_key) > 128:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "MISSING_IDEMPOTENCY_KEY",
                    "message": (
                        "An Idempotency-Key header (or idempotency_key field, 4-128 chars) "
                        "is required for Video Studio job submissions."
                    ),
                    "request_id": req_id,
                }
            },
        )

    rows = await repo.list_key_metadata(auth.user.user_id)
    user_keys = [
        UserActiveKey(key_id=r.key_id, provider_id=r.provider_id, status=r.status) for r in rows
    ]
    gate = evaluate_tier1_workspace_gate(user_keys, catalog)
    if not gate.allowed:
        return JSONResponse(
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

    # Invariant #2: Explicit Alibaba Cloud Free-Quota Guard check BEFORE queueing or fallback
    norm_model = body.model_id.strip()
    if (
        norm_model.lower() != "auto"
        and norm_model.lower() in ALIBABA_RAW_NAMES
        and not body.acknowledge_free_quota_terms
    ):
        return _alibaba_error(AlibabaTermsRequiredError(), req_id)

    has_video_key = multimodal.has_active_capability_key(
        capability="video_gen",
        active_keys=user_keys,
        allow_paid_escalation=body.allow_paid_escalation,
    )

    # Decide whether to run async video queue or 4-Frame Storyboard Fallback
    should_storyboard = body.mode == "storyboard" or (
        not has_video_key and (body.mode == "auto" or body.fallback_to_storyboard)
    )

    if not should_storyboard:
        # Validate candidate selection & Alibaba free-quota guard before enqueueing!
        try:
            await multimodal.select_candidates(
                user_id=auth.user.user_id,
                capability="video_gen",
                requested_model=body.model_id,
                active_keys=user_keys,
                privacy_shield=body.privacy_shield,
                allow_paid_escalation=body.allow_paid_escalation,
                acknowledge_free_quota_terms=body.acknowledge_free_quota_terms,
            )
        except ModelCompatibilityError as exc:
            return _compat_error(exc, req_id)
        except AlibabaTermsRequiredError as exc:
            return _alibaba_error(exc, req_id)
        except ChatExecutionExhaustedError as exc:
            return _exhausted_error(exc, req_id)

        now_iso = datetime.now(UTC).isoformat()
        candidate_job = VideoJobRecord(
            job_id=str(uuid.uuid4()),
            user_id=auth.user.user_id,
            idempotency_key_hash=hashlib.sha256(idem_key.encode("utf-8")).hexdigest(),
            status="queued",
            mode="video",
            progress_pct=0,
            prompt=redact_string(body.prompt.strip()),
            prompt_summary=redact_string(body.prompt.strip()[:300]),
            aspect_ratio=body.aspect_ratio,
            duration_seconds=body.duration_seconds,
            requested_model=body.model_id,
            thread_id=body.thread_id,
            privacy_shield=body.privacy_shield,
            allow_paid_escalation=body.allow_paid_escalation,
            acknowledge_free_quota_terms=body.acknowledge_free_quota_terms,
            retry_count=0,
            max_retries=2,
            max_duration_seconds=body.max_duration_seconds,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
            created_at=now_iso,
            updated_at=now_iso,
        )
        stored_job, created_new = await job_store.submit_or_get_idempotent(
            user_id=auth.user.user_id,
            idempotency_key=idem_key,
            record=candidate_job,
            enqueue=True,
        )
        payload = await build_video_job_response_dict(
            record=stored_job,
            media_repo=media_repo,
            r2_storage=r2_storage,
        )
        return JSONResponse(status_code=202 if created_new else 200, content=payload)

    # Check idempotency BEFORE running 4-Frame Storyboard Fallback so duplicate submissions
    # never spawn duplicate image_gen provider calls!
    placeholder_id = str(uuid.uuid4())
    now_iso = datetime.now(UTC).isoformat()
    placeholder = VideoJobRecord(
        job_id=placeholder_id,
        user_id=auth.user.user_id,
        idempotency_key_hash=hashlib.sha256(idem_key.encode("utf-8")).hexdigest(),
        status="running",
        mode="storyboard",
        progress_pct=15,
        prompt=redact_string(body.prompt.strip()),
        prompt_summary=redact_string(body.prompt.strip()[:300]),
        aspect_ratio=body.aspect_ratio,
        duration_seconds=body.duration_seconds,
        requested_model=body.model_id,
        thread_id=body.thread_id,
        privacy_shield=body.privacy_shield,
        allow_paid_escalation=body.allow_paid_escalation,
        acknowledge_free_quota_terms=body.acknowledge_free_quota_terms,
        max_duration_seconds=body.max_duration_seconds,
        started_at=now_iso,
        created_at=now_iso,
        updated_at=now_iso,
    )
    stored_sb, created_new_sb = await job_store.submit_or_get_idempotent(
        user_id=auth.user.user_id,
        idempotency_key=idem_key,
        record=placeholder,
        enqueue=False,
    )
    if not created_new_sb:
        existing_payload = await build_video_job_response_dict(
            record=stored_sb,
            media_repo=media_repo,
            r2_storage=r2_storage,
        )
        return JSONResponse(status_code=200, content=existing_payload)

    try:
        frames, provider_id, model_id, sb_meta = await execute_storyboard_fallback(
            user_id=auth.user.user_id,
            prompt=body.prompt,
            aspect_ratio=body.aspect_ratio,
            thread_id=body.thread_id,
            privacy_shield=body.privacy_shield,
            acknowledge_free_quota_terms=body.acknowledge_free_quota_terms,
            active_keys=user_keys,
            chat_executor=chat_executor,
            multimodal=multimodal,
            media_repo=media_repo,
            r2_storage=r2_storage,
            request_id=req_id,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except AlibabaTermsRequiredError as exc:
        return _alibaba_error(exc, req_id)
    except ChatExecutionExhaustedError as exc:
        stored_sb.status = "failed"
        stored_sb.error_code = exc.code
        stored_sb.error_message = exc.message
        stored_sb.updated_at = datetime.now(UTC).isoformat()
        await job_store.save_job(stored_sb)
        return _exhausted_error(exc, req_id)

    stored_sb.status = "succeeded"
    stored_sb.progress_pct = 100
    stored_sb.frame_records = frames
    stored_sb.provider_id = provider_id
    stored_sb.model_id = model_id
    stored_sb.velqora_meta = sb_meta
    stored_sb.updated_at = datetime.now(UTC).isoformat()
    await job_store.save_job(stored_sb)

    payload = await build_video_job_response_dict(
        record=stored_sb,
        media_repo=media_repo,
        r2_storage=r2_storage,
    )
    return JSONResponse(status_code=200, content=payload)


@router.get("/jobs/{job_id}")
async def get_video_studio_job(
    job_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    job_store: Annotated[VideoJobStore, Depends(get_video_job_store)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Return tenant-isolated Video Studio job progress, signed video URL, or storyboard frames."""
    req_id = _req_id(x_request_id)
    record = await job_store.get_job(user_id=auth.user.user_id, job_id=job_id)
    if record is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "VIDEO_JOB_NOT_FOUND",
                    "message": "Video Studio job not found",
                    "request_id": req_id,
                }
            },
        )
    payload = await build_video_job_response_dict(
        record=record,
        media_repo=media_repo,
        r2_storage=r2_storage,
    )
    return JSONResponse(status_code=200, content=payload)
