"""Auto-routed Streaming & Non-Streaming BYOK Chat Completions Gateway (Trust Zone 3)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..auth.virtual_keys import GatewayPrincipal
from ..core.config import GatewaySettings
from ..core.rate_limit import AuthRateLimiter, RateLimitExceededError
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.chat_repository import ChatMessageRecord, ChatRepository
from ..db.virtual_keys_repository import VirtualKeysRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import (
    CONTINUATION_SYSTEM_INSTRUCTION,
    ChatExecutionExhaustedError,
    ChatGatewayExecutor,
    RouteExecutionMeta,
    deduplicate_continuation_text,
)
from ..gateway.intent import AttachmentHint, IntentClassifier
from ..gateway.registry import ProviderMetadata
from ..gateway.router import (
    ModelCompatibilityError,
    UserActiveKey,
    evaluate_tier1_workspace_gate,
    resolve_agent_mode,
)
from .deps import (
    get_cfg,
    get_chat_executor,
    get_chat_gateway_principal,
    get_chat_rate_limiter,
    get_chat_repo,
    get_provider_catalog,
    get_repo,
    get_virtual_keys_repo,
)

router = APIRouter(tags=["Chat & Routing Gateway (Zone 3)"])

_IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")


class ChatCompletionMessageIn(BaseModel):
    """Single OpenAI-compatible input message."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1)


class ChatAttachmentIn(BaseModel):
    """Optional attachment metadata for intent classification and compatibility guards."""

    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=128)


class ChatCompletionRequestBody(BaseModel):
    """Auto-routed chat completion payload (streaming and non-streaming)."""

    model: str = Field(default="auto", min_length=1, max_length=128)
    messages: list[ChatCompletionMessageIn] = Field(min_length=1, max_length=128)
    stream: bool = False
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    agent_mode: str = Field(default="general", min_length=1, max_length=64)
    privacy_shield: bool | None = None
    allow_paid_escalation: bool | None = None
    thread_id: str | None = None
    parent_message_id: str | None = None
    continue_message_id: str | None = None
    attachments: list[ChatAttachmentIn] = Field(default_factory=list, max_length=20)


def _req_id(x_request_id: str | None) -> str:
    return redact_string(x_request_id) if x_request_id else str(uuid.uuid4())


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "127.0.0.1"


def _parse_mock_scenarios(
    *,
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


def _extra_required_capabilities(
    *,
    agent_mode: str,
    model: str,
    attachments: list[ChatAttachmentIn],
) -> tuple[str, ...]:
    extra: list[str] = []
    for att in attachments:
        fname = att.filename.strip().lower()
        ctype = (att.content_type or "").strip().lower()
        if fname.endswith(_IMAGE_EXTENSIONS) or ctype.startswith("image/"):
            if "vision_in" not in extra:
                extra.append("vision_in")
    norm_mode = agent_mode.strip().lower()
    if model.strip().lower() != "auto" and norm_mode in {
        "image_studio",
        "image-studio",
        "image",
        "image_gen",
    }:
        if "image_gen" not in extra:
            extra.append("image_gen")
    return tuple(extra)


def _last_user_prompt(messages: list[ChatCompletionMessageIn]) -> str:
    for msg in reversed(messages):
        if msg.role == "user":
            return msg.content
    return messages[-1].content if messages else ""


def _compat_error_response(exc: ModelCompatibilityError, req_id: str) -> JSONResponse:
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


@router.post("/v1/chat/completions", response_model=None)
async def create_chat_completion(
    body: ChatCompletionRequestBody,
    request: Request,
    auth: Annotated[GatewayPrincipal, Depends(get_chat_gateway_principal)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
    vk_repo: Annotated[VirtualKeysRepository, Depends(get_virtual_keys_repo)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    limiter: Annotated[AuthRateLimiter, Depends(get_chat_rate_limiter)],
    executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> Response:
    """Execute Auto-routed chat completion or SSE stream with real-time failover & persistence."""
    req_id = _req_id(x_request_id)
    ip = _client_ip(request)

    if auth.virtual_key is not None and auth.virtual_key.allowed_agent_modes is not None:
        requested_mode = resolve_agent_mode(body.agent_mode).mode
        allowed_canonical = {
            resolve_agent_mode(m).mode for m in auth.virtual_key.allowed_agent_modes
        }
        if requested_mode not in allowed_canonical:
            return JSONResponse(
                status_code=403,
                content={
                    "error": {
                        "code": "VIRTUAL_KEY_AGENT_MODE_FORBIDDEN",
                        "message": (
                            f"Virtual API key is not authorized for agent mode '{requested_mode}'"
                        ),
                        "request_id": req_id,
                    }
                },
            )

    prefs = await vk_repo.get_routing_preferences(auth.user.user_id)
    # Zero-Burn Paid Escalation Guard: Auto Mode can escalate to Tier 4 ONLY when the user
    # explicitly opted in via account routing settings (unless explicitly disabled per request).
    effective_allow_paid = prefs.allow_paid_escalation and (body.allow_paid_escalation is not False)
    effective_privacy_shield = (
        prefs.privacy_shield if body.privacy_shield is None else body.privacy_shield
    )

    try:
        await limiter.check_rate_limit(
            route_group="chat_completions",
            client_ip=ip,
            account_key=auth.user.user_id,
        )
    except RateLimitExceededError as exc:
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": str(exc.retry_after_seconds)},
            content={
                "error": {
                    "code": "RATE_LIMIT_EXCEEDED",
                    "message": "Rate limit exceeded for chat completions",
                    "request_id": req_id,
                }
            },
        )

    owned_rows = await repo.list_key_metadata(auth.user.user_id)
    user_keys = [
        UserActiveKey(
            key_id=r.key_id,
            provider_id=r.provider_id,
            status=r.status,
        )
        for r in owned_rows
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
                        "to unlock chat."
                    ),
                    "required_tier1_keys": gate.required_tier1_count,
                    "active_tier1_keys": gate.active_tier1_count,
                    "request_id": req_id,
                }
            },
        )

    # Hard Execution Guard pre-check before any persistence mutation or outbound socket call
    extra_caps = _extra_required_capabilities(
        agent_mode=body.agent_mode,
        model=body.model,
        attachments=body.attachments,
    )
    try:
        executor._router.check_manual_model_compatibility(
            user_keys=user_keys,
            model=body.model,
            agent_mode=body.agent_mode,
            extra_required_capabilities=extra_caps,
            allow_paid_escalation=effective_allow_paid,
            privacy_shield=effective_privacy_shield,
        )
    except ModelCompatibilityError as exc:
        return _compat_error_response(exc, req_id)

    # Sub-150ms General Chat Intent Redirection Classifier (zero external network calls)
    attachment_hints = tuple(
        AttachmentHint(filename=a.filename, content_type=a.content_type) for a in body.attachments
    )
    intent_result = IntentClassifier(catalog).classify(
        agent_mode=body.agent_mode,
        prompt=_last_user_prompt(body.messages),
        user_keys=user_keys,
        attachments=attachment_hints,
    )
    delegation_dict = intent_result.to_dict() if intent_result is not None else None

    # Validate optional thread_id / parent_message_id / continue_message_id with strict tenant check
    persisted_user_msg: ChatMessageRecord | None = None
    persisted_assistant_msg: ChatMessageRecord | None = None
    continuation_prefix = ""
    normalized_messages = [ChatMessage(role=m.role, content=m.content) for m in body.messages]

    if body.thread_id is not None:
        thread = await chat_repo.get_thread(user_id=auth.user.user_id, thread_id=body.thread_id)
        if thread is None:
            return JSONResponse(
                status_code=404,
                content={
                    "error": {
                        "code": "HTTP_404",
                        "message": "Thread not found",
                        "request_id": req_id,
                    }
                },
            )
        if body.continue_message_id is not None:
            existing_assistant = await chat_repo.get_message(
                user_id=auth.user.user_id,
                thread_id=body.thread_id,
                message_id=body.continue_message_id,
            )
            if existing_assistant is None:
                return JSONResponse(
                    status_code=404,
                    content={
                        "error": {
                            "code": "HTTP_404",
                            "message": "Message to continue not found",
                            "request_id": req_id,
                        }
                    },
                )
            persisted_assistant_msg = existing_assistant
            continuation_prefix = existing_assistant.content
            if continuation_prefix:
                normalized_messages = [
                    *normalized_messages,
                    ChatMessage(role="assistant", content=continuation_prefix),
                    ChatMessage(role="user", content=CONTINUATION_SYSTEM_INSTRUCTION),
                ]
        else:
            if body.parent_message_id is not None:
                parent_msg = await chat_repo.get_message(
                    user_id=auth.user.user_id,
                    thread_id=body.thread_id,
                    message_id=body.parent_message_id,
                )
                if parent_msg is None:
                    return JSONResponse(
                        status_code=404,
                        content={
                            "error": {
                                "code": "HTTP_404",
                                "message": "Parent message not found",
                                "request_id": req_id,
                            }
                        },
                    )
            last_msg = body.messages[-1]
            persisted_user_msg = await chat_repo.create_message(
                user_id=auth.user.user_id,
                thread_id=body.thread_id,
                role=last_msg.role,
                content=last_msg.content,
                parent_message_id=body.parent_message_id,
                status="completed",
            )

    mock_scenarios = _parse_mock_scenarios(cfg=cfg, header_value=x_mock_provider_scenarios)

    try:
        if body.stream:
            if body.thread_id is not None and persisted_assistant_msg is None:
                persisted_assistant_msg = await chat_repo.create_message(
                    user_id=auth.user.user_id,
                    thread_id=body.thread_id,
                    role="assistant",
                    content="",
                    parent_message_id=(
                        persisted_user_msg.message_id
                        if persisted_user_msg is not None
                        else body.parent_message_id
                    ),
                    status="streaming",
                )

            asst_id = (
                persisted_assistant_msg.message_id if persisted_assistant_msg is not None else None
            )
            usr_id = persisted_user_msg.message_id if persisted_user_msg is not None else None

            async def _on_complete(full_text: str, final_meta: RouteExecutionMeta) -> None:
                if body.thread_id is None or asst_id is None:
                    return
                merged = (
                    continuation_prefix
                    + deduplicate_continuation_text(continuation_prefix, full_text)
                    if continuation_prefix
                    else full_text
                )
                await chat_repo.update_message(
                    user_id=auth.user.user_id,
                    thread_id=body.thread_id,
                    message_id=asst_id,
                    content=merged,
                    status="completed",
                    provider_id=final_meta.provider_id,
                    model_id=final_meta.model_id,
                    clear_provider_error_code=True,
                    metadata_json=final_meta.to_dict(),
                )

            async def _on_interrupted(
                partial_text: str,
                error_code: str,
                interrupted_meta: RouteExecutionMeta,
            ) -> None:
                if body.thread_id is None or asst_id is None:
                    return
                merged = (
                    continuation_prefix
                    + deduplicate_continuation_text(continuation_prefix, partial_text)
                    if continuation_prefix
                    else partial_text
                )
                await chat_repo.update_message(
                    user_id=auth.user.user_id,
                    thread_id=body.thread_id,
                    message_id=asst_id,
                    content=merged,
                    status="interrupted",
                    provider_id=interrupted_meta.provider_id,
                    model_id=interrupted_meta.model_id,
                    provider_error_code=error_code,
                    metadata_json=interrupted_meta.to_dict(),
                )

            meta, sse_iter = await executor.start_stream(
                user_id=auth.user.user_id,
                user_keys=user_keys,
                model=body.model,
                messages=normalized_messages,
                agent_mode=body.agent_mode,
                privacy_shield=effective_privacy_shield,
                allow_paid_escalation=effective_allow_paid,
                temperature=body.temperature,
                max_tokens=body.max_tokens,
                request_id=req_id,
                mock_scenarios=mock_scenarios,
                extra_required_capabilities=extra_caps,
                delegation=delegation_dict,
                thread_id=body.thread_id,
                user_message_id=usr_id,
                assistant_message_id=asst_id,
                on_stream_complete=_on_complete if body.thread_id is not None else None,
                on_stream_interrupted=_on_interrupted if body.thread_id is not None else None,
            )
            return StreamingResponse(
                sse_iter,
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache, no-store",
                    "X-Accel-Buffering": "no",
                    "X-Velqora-Provider": meta.provider_id,
                    "X-Velqora-Model": meta.model_id,
                    "X-Velqora-Failover-Count": str(meta.failover_count),
                },
            )

        usr_id = persisted_user_msg.message_id if persisted_user_msg is not None else None
        result = await executor.execute_completion(
            user_id=auth.user.user_id,
            user_keys=user_keys,
            model=body.model,
            messages=normalized_messages,
            agent_mode=body.agent_mode,
            privacy_shield=effective_privacy_shield,
            allow_paid_escalation=effective_allow_paid,
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            request_id=req_id,
            mock_scenarios=mock_scenarios,
            extra_required_capabilities=extra_caps,
            delegation=delegation_dict,
            thread_id=body.thread_id,
            user_message_id=usr_id,
            assistant_message_id=(
                persisted_assistant_msg.message_id if persisted_assistant_msg is not None else None
            ),
        )
    except ModelCompatibilityError as exc:
        return _compat_error_response(exc, req_id)
    except ChatExecutionExhaustedError as exc:
        if body.thread_id is not None and persisted_assistant_msg is not None:
            await chat_repo.update_message(
                user_id=auth.user.user_id,
                thread_id=body.thread_id,
                message_id=persisted_assistant_msg.message_id,
                status="error",
                provider_error_code=exc.code,
            )
        err_headers: dict[str, str] = {}
        if exc.status_code == 429 and exc.retry_after_seconds is not None:
            err_headers["Retry-After"] = str(exc.retry_after_seconds)
        return JSONResponse(
            status_code=exc.status_code,
            headers=err_headers,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                }
            },
        )

    final_content = result.completion.content
    meta_dict = result.meta.to_dict()
    if body.thread_id is not None:
        if persisted_assistant_msg is not None:
            merged_content = (
                continuation_prefix
                + deduplicate_continuation_text(continuation_prefix, final_content)
                if continuation_prefix
                else final_content
            )
            updated_asst = await chat_repo.update_message(
                user_id=auth.user.user_id,
                thread_id=body.thread_id,
                message_id=persisted_assistant_msg.message_id,
                content=merged_content,
                status="completed",
                provider_id=result.meta.provider_id,
                model_id=result.meta.model_id,
                clear_provider_error_code=True,
                metadata_json=meta_dict,
            )
            final_content = merged_content
            if updated_asst is not None:
                meta_dict["assistant_message_id"] = updated_asst.message_id
        else:
            created_asst = await chat_repo.create_message(
                user_id=auth.user.user_id,
                thread_id=body.thread_id,
                role="assistant",
                content=final_content,
                parent_message_id=(
                    persisted_user_msg.message_id
                    if persisted_user_msg is not None
                    else body.parent_message_id
                ),
                status="completed",
                provider_id=result.meta.provider_id,
                model_id=result.meta.model_id,
                metadata_json=meta_dict,
            )
            if created_asst is not None:
                meta_dict["assistant_message_id"] = created_asst.message_id

    payload: dict[str, Any] = {
        "id": result.completion.id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": result.meta.model_id,
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": final_content,
                },
                "finish_reason": result.completion.finish_reason or "stop",
            }
        ],
        "usage": {
            "prompt_tokens": result.completion.usage.prompt_tokens,
            "completion_tokens": result.completion.usage.completion_tokens,
            "total_tokens": result.completion.usage.total_tokens,
        },
        "velqora_meta": meta_dict,
    }
    return JSONResponse(
        status_code=200,
        headers={
            "X-Velqora-Provider": result.meta.provider_id,
            "X-Velqora-Model": result.meta.model_id,
            "X-Velqora-Failover-Count": str(result.meta.failover_count),
        },
        content=payload,
    )
