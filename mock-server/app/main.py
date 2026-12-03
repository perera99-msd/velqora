"""Deterministic OpenAI-compatible Mock Provider Server for routing & recovery testing."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

app = FastAPI(title="VELQORA Mock Provider Server", version="0.1.0-sprint0")

SUPPORTED_SCENARIOS = (
    "mock-ok",
    "mock-429-rpm",
    "mock-429-rpd",
    "mock-401",
    "mock-503",
    "mock-slow-ttft",
    "mock-midstream-error",
    "mock-malformed-json",
)


class ChatMessage(BaseModel):
    role: str
    content: str


class MockChatCompletionRequest(BaseModel):
    model: str = "mock-ok"
    messages: list[ChatMessage]
    stream: bool = False


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness check for mock provider server."""
    return {"status": "ok", "service": "velqora-mock-server", "version": "0.1.0-sprint0"}


@app.get("/v1/models")
async def list_models() -> dict[str, Any]:
    """Expose supported mock scenario model IDs."""
    return {
        "object": "list",
        "data": [{"id": model_id, "object": "model"} for model_id in SUPPORTED_SCENARIOS],
    }


def _build_sse_chunk(completion_id: str, model: str, content: str) -> str:
    payload = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {"content": content},
                "finish_reason": None,
            }
        ],
    }
    return f"data: {json.dumps(payload)}\n\n"


async def _stream_ok(completion_id: str, model: str, delay_ms: int) -> AsyncIterator[str]:
    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)
    for token in ("VELQORA ", "mock ", "stream ", "healthy."):
        yield _build_sse_chunk(completion_id, model, token)
        await asyncio.sleep(0.01)
    done_chunk = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": model,
        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
    }
    yield f"data: {json.dumps(done_chunk)}\n\n"
    yield "data: [DONE]\n\n"


async def _stream_midstream_error(completion_id: str, model: str) -> AsyncIterator[str]:
    for token in ("Partial ", "tokens ", "received "):
        yield _build_sse_chunk(completion_id, model, token)
        await asyncio.sleep(0.01)
    error_payload = {
        "error": {
            "code": "MIDSTREAM_PROVIDER_TIMEOUT",
            "message": "Simulated mid-stream provider error after partial tokens.",
        }
    }
    yield f"data: {json.dumps(error_payload)}\n\n"


async def _stream_malformed_json() -> AsyncIterator[str]:
    yield "data: {not_valid_json_chunk\n\n"


@app.post("/v1/chat/completions", response_model=None)
async def chat_completions(
    payload: MockChatCompletionRequest,
    x_mock_scenario: str | None = Header(default=None),
    x_mock_delay_ms: int = Header(default=2500),
) -> Response:
    """Deterministically simulate provider responses and failure conditions."""
    scenario = x_mock_scenario or payload.model
    completion_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"

    if scenario == "mock-429-rpm":
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "60"},
            content={
                "error": {
                    "code": "rate_limit_rpm",
                    "message": "Simulated 429 RPM rate limit exceeded.",
                }
            },
        )

    if scenario == "mock-429-rpd":
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "86400", "X-Quota-Scope": "rpd"},
            content={
                "error": {
                    "code": "quota_exhausted_rpd",
                    "message": "Simulated 429 daily RPD quota exhausted until UTC reset.",
                }
            },
        )

    if scenario == "mock-401":
        return JSONResponse(
            status_code=401,
            content={
                "error": {
                    "code": "invalid_api_key",
                    "message": "Simulated 401 unauthorized API key.",
                }
            },
        )

    if scenario == "mock-503":
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "15"},
            content={
                "error": {
                    "code": "provider_unavailable",
                    "message": "Simulated 503 upstream provider outage.",
                }
            },
        )

    if scenario == "mock-malformed-json":
        if payload.stream:
            return StreamingResponse(_stream_malformed_json(), media_type="text/event-stream")
        return Response(content='{"id": "broken", "choices": [', media_type="application/json")

    if scenario == "mock-midstream-error":
        return StreamingResponse(
            _stream_midstream_error(completion_id, payload.model),
            media_type="text/event-stream",
        )

    delay_ms = max(0, x_mock_delay_ms) if scenario == "mock-slow-ttft" else 0

    if payload.stream:
        return StreamingResponse(
            _stream_ok(completion_id, payload.model, delay_ms),
            media_type="text/event-stream",
        )

    if delay_ms > 0:
        await asyncio.sleep(delay_ms / 1000.0)

    return JSONResponse(
        status_code=200,
        content={
            "id": completion_id,
            "object": "chat.completion",
            "created": int(time.time()),
            "model": payload.model,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "VELQORA mock response healthy.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
        },
    )
