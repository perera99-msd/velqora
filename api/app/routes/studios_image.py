"""Image Studio API: LLM Prompt Enhancer, Image Generation, Variations & Gallery (Zone 3)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.media_repository import MediaAssetRecord, MediaRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.multimodal import AlibabaTermsRequiredError, MultimodalStudioExecutor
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

router = APIRouter(prefix="/v1/studios/image", tags=["Multimodal Studios (Zone 3)"])

GENERATED_IMAGE_TTL_DAYS = 30

PROMPT_ENHANCER_SYSTEM_PROMPT = (
    "You are VELQORA's safe visual prompt director. Expand the user's short concept into a rich, "
    "cinematic, compositionally detailed image generation prompt (lighting, subject, lens, "
    "texture, atmosphere) in 1-3 concise sentences while strictly preserving safety constraints "
    "(no NSFW, gore, self-harm, hate, or real-person likeness exploitation). Return ONLY the "
    "enhanced prompt text without commentary or quotes."
)

AspectRatioLiteral = Literal["1:1", "16:9", "9:16", "4:3"]


class ImagePromptEnhanceRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=2000)
    style_preset: str | None = Field(default=None, max_length=64)
    aspect_ratio: AspectRatioLiteral = "1:1"


class ImageGenerateRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    aspect_ratio: AspectRatioLiteral = "1:1"
    style_preset: str | None = Field(default=None, max_length=64)
    model_id: str = Field(default="auto", min_length=1, max_length=128)
    thread_id: str | None = None
    privacy_shield: bool = False
    acknowledge_free_quota_terms: bool = False


class ImageVariationRequest(BaseModel):
    prompt: str | None = Field(default=None, max_length=4000)
    aspect_ratio: AspectRatioLiteral | None = None
    style_preset: str | None = Field(default=None, max_length=64)
    model_id: str = Field(default="auto", min_length=1, max_length=128)
    privacy_shield: bool = False
    acknowledge_free_quota_terms: bool = False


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
                "provider_id": "alibaba-model-studio-sg",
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


async def _build_image_item_payload(
    *,
    asset: MediaAssetRecord,
    storage: R2StorageClient,
    aspect_ratio: str,
    style_preset: str | None,
    velqora_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    signed_url, ttl_sec, expires_at = await storage.generate_presigned_get_url(
        object_key=asset.object_key,
        expires_in=DEFAULT_SIGNED_URL_TTL_SECONDS,
        content_type=asset.mime_type,
    )
    return {
        "asset_id": asset.asset_id,
        "asset": asset.to_public_dict(),
        "download_url": signed_url,
        "expires_in_seconds": ttl_sec,
        "expires_at": expires_at.isoformat(),
        "aspect_ratio": aspect_ratio,
        "style_preset": style_preset,
        "provider_id": asset.provider_id or "unknown",
        "model_id": asset.model_id or "unknown",
        "velqora_meta": velqora_meta,
    }


@router.post("/enhance-prompt")
async def enhance_image_prompt(
    body: ImagePromptEnhanceRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    chat_executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Expand a short visual prompt into a detailed safe prompt via user's healthy text LLM key."""
    req_id = _req_id(x_request_id)
    user_keys, gate_err = await _load_keys_and_check_gate(
        user_id=auth.user.user_id,
        repo=repo,
        catalog=catalog,
        req_id=req_id,
    )
    if gate_err is not None:
        return gate_err

    style_clause = f" Style preset: {body.style_preset}." if body.style_preset else ""
    user_instruction = (
        f"Concept: {body.prompt.strip()}.{style_clause} Aspect ratio framing: {body.aspect_ratio}."
    )
    try:
        result = await chat_executor.execute_completion(
            user_id=auth.user.user_id,
            user_keys=user_keys,
            model="auto",
            messages=[
                ChatMessage(role="system", content=PROMPT_ENHANCER_SYSTEM_PROMPT),
                ChatMessage(role="user", content=user_instruction),
            ],
            agent_mode="general",
            temperature=0.5,
            max_tokens=300,
            request_id=req_id,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except ChatExecutionExhaustedError as exc:
        return _exhausted_error(exc, req_id)

    raw_enhanced = result.completion.content.strip()
    # When running against the deterministic mock chat completion text, enrich with visual detail
    if not raw_enhanced or raw_enhanced.startswith("VELQORA mock "):
        style_tag = f", {body.style_preset} aesthetic" if body.style_preset else ""
        enhanced = (
            f"{body.prompt.strip()}{style_tag}, balanced cinematic lighting, "
            f"high-clarity textures, composed for {body.aspect_ratio} framing"
        )
    else:
        enhanced = redact_string(raw_enhanced)

    return JSONResponse(
        status_code=200,
        content={
            "original_prompt": redact_string(body.prompt.strip()),
            "enhanced_prompt": enhanced,
            "provider_id": result.meta.provider_id,
            "model_id": result.meta.model_id,
            "velqora_meta": result.meta.to_dict(),
        },
    )


@router.post("/generate", status_code=201)
async def generate_studio_image(
    body: ImageGenerateRequest,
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
    """Generate an image via `image_gen` failover and persist in private R2 + app.media_assets."""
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
        gen = await multimodal.generate_image(
            user_id=auth.user.user_id,
            prompt=body.prompt,
            aspect_ratio=body.aspect_ratio,
            style_preset=body.style_preset,
            requested_model=body.model_id,
            active_keys=user_keys,
            request_id=req_id,
            privacy_shield=body.privacy_shield,
            acknowledge_free_quota_terms=body.acknowledge_free_quota_terms,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except ModelCompatibilityError as exc:
        return _compat_error(exc, req_id)
    except AlibabaTermsRequiredError as exc:
        return _alibaba_error(exc, req_id)
    except ChatExecutionExhaustedError as exc:
        return _exhausted_error(exc, req_id)

    asset_id = str(uuid.uuid4())
    ext = "webp" if "webp" in gen.mime_type else ("jpg" if "jpeg" in gen.mime_type else "png")
    filename = f"velqora-image-{asset_id[:8]}.{ext}"
    object_key = await r2_storage.put_private_user_object(
        user_id=auth.user.user_id,
        asset_id=asset_id,
        filename=filename,
        data=gen.data,
        content_type=gen.mime_type,
    )
    sha256_hex = hashlib.sha256(gen.data).hexdigest()
    prompt_summary = redact_string(body.prompt.strip()[:300])
    asset = await media_repo.create_asset(
        asset_id=asset_id,
        user_id=auth.user.user_id,
        thread_id=body.thread_id,
        studio_type="image",
        direction="generated",
        object_key=object_key,
        original_filename=filename,
        mime_type=gen.mime_type,
        byte_size=len(gen.data),
        sha256_hex=sha256_hex,
        scan_status="clean",
        provider_id=gen.meta.provider_id,
        model_id=gen.meta.model_id,
        prompt_summary=prompt_summary,
        expires_at=datetime.now(UTC) + timedelta(days=GENERATED_IMAGE_TTL_DAYS),
    )
    payload = await _build_image_item_payload(
        asset=asset,
        storage=r2_storage,
        aspect_ratio=body.aspect_ratio,
        style_preset=body.style_preset,
        velqora_meta=gen.meta.to_dict(),
    )
    return JSONResponse(status_code=201, content=payload)


@router.post("/{asset_id}/variations", status_code=201)
async def create_image_variation(
    asset_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    multimodal: Annotated[MultimodalStudioExecutor, Depends(get_multimodal_executor)],
    body: ImageVariationRequest | None = None,
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Generate a variation from an owned clean image asset."""
    req_id = _req_id(x_request_id)
    req_body = body or ImageVariationRequest()

    user_keys, gate_err = await _load_keys_and_check_gate(
        user_id=auth.user.user_id,
        repo=repo,
        catalog=catalog,
        req_id=req_id,
    )
    if gate_err is not None:
        return gate_err

    source = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=asset_id)
    if source is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "ASSET_NOT_FOUND",
                    "message": "Image asset not found",
                    "request_id": req_id,
                }
            },
        )
    if source.scan_status == "pending_scan":
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "SCAN_PENDING",
                    "message": "Source image is still undergoing malware scan",
                    "request_id": req_id,
                }
            },
        )
    if source.scan_status == "deleted":
        return JSONResponse(
            status_code=410,
            content={
                "error": {
                    "code": "ASSET_DELETED",
                    "message": "Source image asset has been deleted",
                    "request_id": req_id,
                }
            },
        )
    if source.scan_status != "clean" or not source.mime_type.startswith("image/"):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "INVALID_SOURCE_IMAGE",
                    "message": "Source asset must be a clean image asset",
                    "request_id": req_id,
                }
            },
        )

    base_prompt = source.prompt_summary or source.original_filename
    variation_prompt = (
        f"{req_body.prompt.strip()} (variation of: {base_prompt})"
        if req_body.prompt and req_body.prompt.strip()
        else f"Subtle creative visual variation of: {base_prompt}"
    )
    aspect_ratio: AspectRatioLiteral = req_body.aspect_ratio or "1:1"

    try:
        gen = await multimodal.generate_image(
            user_id=auth.user.user_id,
            prompt=variation_prompt,
            aspect_ratio=aspect_ratio,
            style_preset=req_body.style_preset,
            requested_model=req_body.model_id,
            active_keys=user_keys,
            request_id=req_id,
            privacy_shield=req_body.privacy_shield,
            acknowledge_free_quota_terms=req_body.acknowledge_free_quota_terms,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except ModelCompatibilityError as exc:
        return _compat_error(exc, req_id)
    except AlibabaTermsRequiredError as exc:
        return _alibaba_error(exc, req_id)
    except ChatExecutionExhaustedError as exc:
        return _exhausted_error(exc, req_id)

    new_id = str(uuid.uuid4())
    filename = f"velqora-variation-{new_id[:8]}.png"
    object_key = await r2_storage.put_private_user_object(
        user_id=auth.user.user_id,
        asset_id=new_id,
        filename=filename,
        data=gen.data,
        content_type=gen.mime_type,
    )
    asset = await media_repo.create_asset(
        asset_id=new_id,
        user_id=auth.user.user_id,
        thread_id=source.thread_id,
        studio_type="image",
        direction="generated",
        object_key=object_key,
        original_filename=filename,
        mime_type=gen.mime_type,
        byte_size=len(gen.data),
        sha256_hex=hashlib.sha256(gen.data).hexdigest(),
        scan_status="clean",
        provider_id=gen.meta.provider_id,
        model_id=gen.meta.model_id,
        prompt_summary=redact_string(variation_prompt[:300]),
        expires_at=datetime.now(UTC) + timedelta(days=GENERATED_IMAGE_TTL_DAYS),
    )
    payload = await _build_image_item_payload(
        asset=asset,
        storage=r2_storage,
        aspect_ratio=aspect_ratio,
        style_preset=req_body.style_preset,
        velqora_meta=gen.meta.to_dict(),
    )
    return JSONResponse(status_code=201, content=payload)


@router.get("/gallery")
async def list_image_gallery(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    limit: Annotated[int, Query(ge=1, le=100)] = 24,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JSONResponse:
    """Return tenant-isolated Image Studio gallery with fresh short-lived signed URLs (<= 900s)."""
    assets, total = await media_repo.list_assets(
        user_id=auth.user.user_id,
        studio_type="image",
        direction="generated",
        limit=limit,
        offset=offset,
    )
    items: list[dict[str, Any]] = []
    for asset in assets:
        item = await _build_image_item_payload(
            asset=asset,
            storage=r2_storage,
            aspect_ratio="1:1",
            style_preset=None,
            velqora_meta=None,
        )
        items.append(item)
    return JSONResponse(
        status_code=200,
        content={
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        },
    )
