"""Auto-routed Streaming & Non-Streaming BYOK Chat Completions Gateway (Trust Zone 3)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.rate_limit import AuthRateLimiter, RateLimitExceededError
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.registry import ProviderMetadata
from ..gateway.router import UserActiveKey, evaluate_tier1_workspace_gate
from .deps import (
    AuthenticatedSession,
    get_cfg,
    get_chat_executor,
    get_chat_rate_limiter,
    get_mfa_verified_session,
    get_provider_catalog,
    get_repo,
)

router = APIRouter(tags=["Chat & Routing Gateway (Zone 3)"])


class ChatCompletionMessageIn(BaseModel):
    """Single OpenAI-compatible input message."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(min_length=1)


class ChatCompletionRequestBody(BaseModel):
    """Auto-routed chat completion payload (streaming and non-streaming)."""

    model: str = Field(default="auto", min_length=1, max_length=128)
    messages: list[ChatCompletionMessageIn] = Field(min_length=1, max_length=128)
    stream: bool = False
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_tokens: int | None = Field(default=None, ge=1, le=32768)
    agent_mode: str = Field(default="general", min_length=1, max_length=64)
    privacy_shield: bool = False
    allow_paid_escalation: bool = False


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


@router.post("/v1/chat/completions", response_model=None)
async def create_chat_completion(
    body: ChatCompletionRequestBody,
    request: Request,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    limiter: Annotated[AuthRateLimiter, Depends(get_chat_rate_limiter)],
    executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> Response:
    """Execute Auto-routed chat completion or SSE stream with real-time failover."""
    req_id = _req_id(x_request_id)
    ip = _client_ip(request)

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

    normalized_messages = [ChatMessage(role=m.role, content=m.content) for m in body.messages]
    mock_scenarios = _parse_mock_scenarios(cfg=cfg, header_value=x_mock_provider_scenarios)

    try:
        if body.stream:
            meta, sse_iter = await executor.start_stream(
                user_id=auth.user.user_id,
                user_keys=user_keys,
                model=body.model,
                messages=normalized_messages,
                agent_mode=body.agent_mode,
                privacy_shield=body.privacy_shield,
                allow_paid_escalation=body.allow_paid_escalation,
                temperature=body.temperature,
                max_tokens=body.max_tokens,
                request_id=req_id,
                mock_scenarios=mock_scenarios,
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

        result = await executor.execute_completion(
            user_id=auth.user.user_id,
            user_keys=user_keys,
            model=body.model,
            messages=normalized_messages,
            agent_mode=body.agent_mode,
            privacy_shield=body.privacy_shield,
            allow_paid_escalation=body.allow_paid_escalation,
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            request_id=req_id,
            mock_scenarios=mock_scenarios,
        )
    except ChatExecutionExhaustedError as exc:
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
                    "content": result.completion.content,
                },
                "finish_reason": result.completion.finish_reason or "stop",
            }
        ],
        "usage": {
            "prompt_tokens": result.completion.usage.prompt_tokens,
            "completion_tokens": result.completion.usage.completion_tokens,
            "total_tokens": result.completion.usage.total_tokens,
        },
        "velqora_meta": result.meta.to_dict(),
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
