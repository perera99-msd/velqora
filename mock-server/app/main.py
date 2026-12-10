"""Deterministic OpenAI-compatible Mock Provider Server for routing & recovery testing."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

app = FastAPI(title="VELQORA Mock Provider Server", version="0.1.0-sprint0")

SUPPORTED_SCENARIOS = (
    "mock-ok",
    "mock-429-rpm",
    "mock-429-rpd",
    "mock-401",
    "mock-503",
    "mock-slow-ttft",
    "mock-midstream-error",
    "mock-continuation-overlap",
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


# ---------------------------------------------------------------------------
# Canary probe endpoints — used by ProviderCanaryRunner for synthetic health checks.
# These return deterministic status codes based on the X-Mock-Canary-Scenario header
# so tests can simulate 410 (deprecated), 429/5xx/timeout (degraded/outage).
# ---------------------------------------------------------------------------


@app.get("/v1/canary/probe")
async def canary_probe(
    x_mock_canary_scenario: str | None = Header(default=None),
    x_mock_delay_ms: int = Header(default=600),
) -> Response:
    """Synthetic health probe for canary worker.

    Scenarios:
      - mock-ok          → 200 (operational)
      - mock-410         → 410 (model deprecated)
      - mock-429         → 429 (rate limited → degraded)
      - mock-503         → 503 (unavailable → degraded/outage)
      - mock-timeout     → exceeds probe timeout (timeout → degraded/outage)
    """
    if x_mock_canary_scenario == "mock-410":
        return JSONResponse(
            status_code=410,
            content={"error": {"code": "model_not_found", "message": "Model deprecated."}},
        )
    if x_mock_canary_scenario == "mock-429":
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "60"},
            content={"error": {"code": "rate_limit", "message": "Simulated 429 rate limit."}},
        )
    if x_mock_canary_scenario == "mock-503":
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "provider_unavailable", "message": "Simulated 503 outage."}},
        )
    if x_mock_canary_scenario == "mock-timeout":
        await asyncio.sleep(max(0.05, x_mock_delay_ms / 1000.0))
        return JSONResponse(status_code=200, content={"status": "ok"})
    return JSONResponse(status_code=200, content={"status": "ok", "service": "velqora-mock-server"})


@app.get("/v1/models", response_model=None)
async def list_models(
    x_mock_scenario: str | None = Header(default=None),
    x_mock_delay_ms: int = Header(default=2500),
) -> Response:
    """Expose supported mock scenario model IDs (and simulate auth/rate/outage checks)."""
    if x_mock_scenario == "mock-401":
        return JSONResponse(
            status_code=401,
            content={
                "error": {"code": "invalid_api_key", "message": "Simulated 401 unauthorized."}
            },
        )
    if x_mock_scenario == "mock-403":
        return JSONResponse(
            status_code=403,
            content={"error": {"code": "forbidden_api_key", "message": "Simulated 403 forbidden."}},
        )
    if x_mock_scenario in {"mock-429-rpm", "mock-429-rpd"}:
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "60"},
            content={"error": {"code": "rate_limit", "message": "Simulated 429 rate limit."}},
        )
    if x_mock_scenario == "mock-503":
        return JSONResponse(
            status_code=503,
            content={"error": {"code": "provider_unavailable", "message": "Simulated 503 outage."}},
        )
    if x_mock_scenario == "mock-malformed-json":
        return Response(content='{"object": "list", "data": [', media_type="application/json")
    if x_mock_scenario == "mock-slow-ttft" and x_mock_delay_ms > 0:
        await asyncio.sleep(x_mock_delay_ms / 1000.0)
    return JSONResponse(
        status_code=200,
        content={
            "object": "list",
            "data": [{"id": model_id, "object": "model"} for model_id in SUPPORTED_SCENARIOS],
        },
    )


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


def _extract_continuation_prefix(messages: list[ChatMessage]) -> str:
    """Return prior assistant partial text if present, else a deterministic overlap prefix."""
    for msg in reversed(messages):
        if msg.role == "assistant" and msg.content:
            return msg.content
    return "Partial tokens received "


async def _stream_continuation_overlap(
    completion_id: str,
    model: str,
    prefix: str,
) -> AsyncIterator[str]:
    yield _build_sse_chunk(completion_id, model, prefix)
    await asyncio.sleep(0.01)
    for token in ("recovered ", "cleanly."):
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

    if scenario == "mock-403":
        return JSONResponse(
            status_code=403,
            content={
                "error": {
                    "code": "forbidden_api_key",
                    "message": "Simulated 403 forbidden API key.",
                }
            },
        )

    if scenario == "mock-redirect":
        return Response(
            status_code=302,
            headers={"Location": "https://evil.redirect.invalid/steal"},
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

    if scenario == "mock-continuation-overlap":
        overlap_prefix = _extract_continuation_prefix(payload.messages)
        if payload.stream:
            return StreamingResponse(
                _stream_continuation_overlap(completion_id, payload.model, overlap_prefix),
                media_type="text/event-stream",
            )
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
                            "content": f"{overlap_prefix}recovered cleanly.",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
            },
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


# ---------------------------------------------------------------------------
# Simulated Google Gemini & Anthropic Messages Endpoints (Sprint 2 Part A)
# ---------------------------------------------------------------------------
def _scenario_error_response(scenario: str | None) -> Response | None:
    if scenario == "mock-401":
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "invalid_api_key", "message": "Simulated 401."}},
        )
    if scenario == "mock-403":
        return JSONResponse(
            status_code=403,
            content={"error": {"code": "forbidden", "message": "Simulated 403."}},
        )
    if scenario in {"mock-429-rpm", "mock-429-rpd"}:
        retry = "86400" if scenario == "mock-429-rpd" else "45"
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": retry},
            content={"error": {"code": "rate_limit", "message": "Simulated 429."}},
        )
    if scenario == "mock-503":
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "15"},
            content={"error": {"code": "provider_unavailable", "message": "Simulated 503."}},
        )
    if scenario == "mock-redirect":
        return Response(
            status_code=302,
            headers={"Location": "https://evil.redirect.invalid/steal"},
        )
    return None


async def _stream_gemini_ok() -> AsyncIterator[str]:
    for piece in ("VELQORA ", "Gemini ", "stream."):
        chunk = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": piece}]},
                    "finishReason": None,
                }
            ]
        }
        yield f"data: {json.dumps(chunk)}\n\n"
        await asyncio.sleep(0.01)
    done_chunk = {
        "candidates": [
            {
                "content": {"role": "model", "parts": []},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 10,
            "candidatesTokenCount": 6,
            "totalTokenCount": 16,
        },
    }
    yield f"data: {json.dumps(done_chunk)}\n\n"


async def _stream_gemini_midstream_drop() -> AsyncIterator[str]:
    chunk = {
        "candidates": [
            {
                "content": {"role": "model", "parts": [{"text": "Partial Gemini "}]},
                "finishReason": None,
            }
        ]
    }
    yield f"data: {json.dumps(chunk)}\n\n"
    err = {"error": {"code": 503, "message": "Simulated mid-stream Gemini drop"}}
    yield f"data: {json.dumps(err)}\n\n"


async def _stream_gemini_continuation_overlap(prefix: str) -> AsyncIterator[str]:
    for piece in (prefix, "recovered ", "cleanly."):
        chunk = {
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"text": piece}]},
                    "finishReason": None,
                }
            ]
        }
        yield f"data: {json.dumps(chunk)}\n\n"
        await asyncio.sleep(0.01)
    done_chunk = {
        "candidates": [
            {
                "content": {"role": "model", "parts": []},
                "finishReason": "STOP",
            }
        ],
        "usageMetadata": {
            "promptTokenCount": 12,
            "candidatesTokenCount": 6,
            "totalTokenCount": 18,
        },
    }
    yield f"data: {json.dumps(done_chunk)}\n\n"


@app.post("/v1beta/models/{model_path:path}", response_model=None)
async def mock_gemini_generate(
    model_path: str,
    payload: dict[str, Any],
    x_mock_scenario: str | None = Header(default=None),
    x_mock_delay_ms: int = Header(default=2500),
) -> Response:
    """Simulate Google Gemini generateContent and streamGenerateContent."""
    if err := _scenario_error_response(x_mock_scenario):
        return err
    if x_mock_scenario == "mock-slow-ttft" and x_mock_delay_ms > 0:
        await asyncio.sleep(x_mock_delay_ms / 1000.0)

    if model_path.endswith(":streamGenerateContent"):
        if x_mock_scenario == "mock-midstream-error":
            return StreamingResponse(
                _stream_gemini_midstream_drop(),
                media_type="text/event-stream",
            )
        if x_mock_scenario == "mock-continuation-overlap":
            prefix = "Partial Gemini "
            for item in reversed(payload.get("contents") or []):
                if isinstance(item, dict) and item.get("role") == "model":
                    parts = item.get("parts") or []
                    text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
                    if text:
                        prefix = text
                        break
            return StreamingResponse(
                _stream_gemini_continuation_overlap(prefix),
                media_type="text/event-stream",
            )
        return StreamingResponse(_stream_gemini_ok(), media_type="text/event-stream")

    return JSONResponse(
        status_code=200,
        content={
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [{"text": "VELQORA Gemini mock response healthy."}],
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": 11,
                "candidatesTokenCount": 6,
                "totalTokenCount": 17,
            },
        },
    )


async def _stream_anthropic_ok(model: str) -> AsyncIterator[str]:
    msg_start = {
        "type": "message_start",
        "message": {
            "id": f"msg_{uuid.uuid4().hex[:10]}",
            "model": model,
            "usage": {"input_tokens": 9},
        },
    }
    yield f"event: message_start\ndata: {json.dumps(msg_start)}\n\n"
    for piece in ("VELQORA ", "Anthropic ", "stream."):
        delta = {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": piece},
        }
        yield f"event: content_block_delta\ndata: {json.dumps(delta)}\n\n"
        await asyncio.sleep(0.01)
    msg_delta = {
        "type": "message_delta",
        "delta": {"stop_reason": "end_turn"},
        "usage": {"output_tokens": 5},
    }
    yield f"event: message_delta\ndata: {json.dumps(msg_delta)}\n\n"
    yield 'event: message_stop\ndata: {"type":"message_stop"}\n\n'


async def _stream_anthropic_midstream_drop(model: str) -> AsyncIterator[str]:
    msg_start = {
        "type": "message_start",
        "message": {"id": f"msg_{uuid.uuid4().hex[:10]}", "model": model},
    }
    yield f"event: message_start\ndata: {json.dumps(msg_start)}\n\n"
    delta = {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "text_delta", "text": "Partial Anthropic "},
    }
    yield f"event: content_block_delta\ndata: {json.dumps(delta)}\n\n"
    err = {
        "type": "error",
        "error": {"type": "overloaded_error", "message": "Simulated mid-stream drop"},
    }
    yield f"event: error\ndata: {json.dumps(err)}\n\n"


@app.post("/v1/messages", response_model=None)
async def mock_anthropic_messages(
    payload: dict[str, Any],
    x_mock_scenario: str | None = Header(default=None),
    x_mock_delay_ms: int = Header(default=2500),
) -> Response:
    """Simulate Anthropic Messages API (non-streaming and SSE streaming)."""
    if err := _scenario_error_response(x_mock_scenario):
        return err
    if x_mock_scenario == "mock-slow-ttft" and x_mock_delay_ms > 0:
        await asyncio.sleep(x_mock_delay_ms / 1000.0)

    model = str(payload.get("model", "claude-sonnet-4-5"))
    if payload.get("stream"):
        if x_mock_scenario == "mock-midstream-error":
            return StreamingResponse(
                _stream_anthropic_midstream_drop(model),
                media_type="text/event-stream",
            )
        return StreamingResponse(_stream_anthropic_ok(model), media_type="text/event-stream")

    return JSONResponse(
        status_code=200,
        content={
            "id": f"msg_{uuid.uuid4().hex[:10]}",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": "VELQORA Anthropic mock response healthy."}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 6},
        },
    )


# ---------------------------------------------------------------------------
# Internal Key Broker contract stub routes (synced with docs/openapi/v1.yaml)
# ---------------------------------------------------------------------------
_MOCK_KEYS: dict[str, dict[str, str]] = {}


class MockInternalStoreRequest(BaseModel):
    user_id: str
    provider_id: str
    plaintext: str = Field(min_length=8)


class MockInternalReplaceRequest(BaseModel):
    user_id: str
    key_id: str
    plaintext: str = Field(min_length=8)


class MockInternalUnwrapRequest(BaseModel):
    user_id: str
    key_id: str
    provider_id: str


class MockInternalDeleteRequest(BaseModel):
    user_id: str
    key_id: str


class MockInternalRecordTestRequest(BaseModel):
    user_id: str
    key_id: str
    mark_invalid: bool = False


def _require_bearer_auth(authorization: str | None) -> JSONResponse | None:
    if not authorization or not authorization.startswith("Bearer "):
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "UNAUTHORIZED", "message": "Unauthorized"}},
        )
    return None


@app.post("/internal/v1/keys/store", status_code=201)
async def mock_internal_store(
    body: MockInternalStoreRequest,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    key_id = str(uuid.uuid4())
    _MOCK_KEYS[key_id] = {
        "user_id": body.user_id,
        "provider_id": body.provider_id,
        "plaintext": body.plaintext,
    }
    return JSONResponse(
        status_code=201,
        content={
            "key_id": key_id,
            "masked_preview": f"...{body.plaintext[-4:]}",
            "fingerprint": hashlib.sha256(body.plaintext.encode("utf-8")).hexdigest()[:16],
            "key_version": 1,
            "dek_version": 1,
        },
    )


@app.post("/internal/v1/keys/replace")
async def mock_internal_replace(
    body: MockInternalReplaceRequest,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    rec = _MOCK_KEYS.get(body.key_id)
    if rec is None or rec["user_id"] != body.user_id:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "NOT_FOUND", "message": "Key not found"}},
        )
    rec["plaintext"] = body.plaintext
    return JSONResponse(
        status_code=200,
        content={
            "key_id": body.key_id,
            "masked_preview": f"...{body.plaintext[-4:]}",
            "fingerprint": hashlib.sha256(body.plaintext.encode("utf-8")).hexdigest()[:16],
            "key_version": 1,
            "dek_version": 1,
        },
    )


@app.post("/internal/v1/keys/unwrap-for-call")
async def mock_internal_unwrap(
    body: MockInternalUnwrapRequest,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    rec = _MOCK_KEYS.get(body.key_id)
    if rec is None or rec["user_id"] != body.user_id:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "NOT_FOUND", "message": "Key not found"}},
        )
    if rec["provider_id"] != body.provider_id:
        return JSONResponse(
            status_code=403,
            content={"error": {"code": "PROVIDER_MISMATCH", "message": "Provider mismatch"}},
        )
    return JSONResponse(
        status_code=200,
        content={
            "key_id": body.key_id,
            "provider_id": rec["provider_id"],
            "plaintext": rec["plaintext"],
            "key_version": 1,
            "dek_version": 1,
        },
    )


@app.post("/internal/v1/keys/record-test")
async def mock_internal_record_test(
    body: MockInternalRecordTestRequest,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    rec = _MOCK_KEYS.get(body.key_id)
    if rec is None or rec["user_id"] != body.user_id:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "NOT_FOUND", "message": "Key not found"}},
        )
    status_val = "invalid" if body.mark_invalid else "active"
    return JSONResponse(
        status_code=200,
        content={"key_id": body.key_id, "status": status_val, "audited": True},
    )


@app.post("/internal/v1/keys/record-use")
async def mock_internal_record_use(
    body: MockInternalRecordTestRequest,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    rec = _MOCK_KEYS.get(body.key_id)
    if rec is None or rec["user_id"] != body.user_id:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "NOT_FOUND", "message": "Key not found"}},
        )
    status_val = "invalid" if body.mark_invalid else rec.get("status", "active")
    rec["status"] = status_val
    return JSONResponse(
        status_code=200,
        content={"key_id": body.key_id, "status": status_val, "audited": True},
    )


@app.post("/internal/v1/keys/delete")
async def mock_internal_delete(
    body: MockInternalDeleteRequest,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    rec = _MOCK_KEYS.get(body.key_id)
    if rec is None or rec["user_id"] != body.user_id:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "NOT_FOUND", "message": "Key not found"}},
        )
    _MOCK_KEYS.pop(body.key_id, None)
    return JSONResponse(status_code=200, content={"key_id": body.key_id, "deleted": True})


@app.post("/internal/v1/users/{user_id}/shred")
async def mock_internal_shred(
    user_id: str,
    authorization: str | None = Header(default=None),
) -> Response:
    if err := _require_bearer_auth(authorization):
        return err
    to_delete = [k for k, v in _MOCK_KEYS.items() if v["user_id"] == user_id]
    for k in to_delete:
        _MOCK_KEYS.pop(k, None)
    return JSONResponse(
        status_code=200,
        content={"user_id": user_id, "shredded": True, "deleted_keys_count": len(to_delete)},
    )


# ---------------------------------------------------------------------------
# Public Auth & Key Vault Gateway contract stubs (synced with docs/openapi/v1.yaml)
# ---------------------------------------------------------------------------
@app.post("/v1/auth/signup", status_code=202)
async def mock_auth_signup() -> JSONResponse:
    return JSONResponse(
        status_code=202,
        content={"message": "If eligible, a verification link has been sent."},
    )


@app.post("/v1/auth/login")
async def mock_auth_login() -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "user_id": str(uuid.uuid4()),
            "csrf_token": "mock-csrf-token",
            "mfa_required": False,
        },
    )


@app.post("/v1/auth/reauth")
async def mock_auth_reauth() -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={"reauth_token": "mock-reauth-token", "expires_in_seconds": 300},
    )


@app.get("/v1/keys")
async def mock_list_keys() -> JSONResponse:
    return JSONResponse(status_code=200, content={"keys": []})


@app.post("/v1/keys/{key_id}/test")
async def mock_test_key(key_id: str) -> JSONResponse:
    del key_id
    return JSONResponse(
        status_code=200,
        content={
            "outcome": "ok",
            "message": "Provider key verified successfully.",
        },
    )


@app.post("/v1/keys", status_code=201)
async def mock_create_key(body: MockInternalStoreRequest) -> JSONResponse:
    return JSONResponse(
        status_code=201,
        content={
            "key_id": str(uuid.uuid4()),
            "provider_id": body.provider_id,
            "masked_preview": "...mock",
            "fingerprint": "0000000000000000",
            "status": "active",
            "key_version": 1,
            "dek_version": 1,
            "created_at": "2026-12-04T00:00:00Z",
        },
    )


# ---------------------------------------------------------------------------
# Sprint 3 Part A: Chat Folders, Threads & Branching contract stubs
# ---------------------------------------------------------------------------
_MOCK_FOLDERS: dict[str, dict[str, Any]] = {}
_MOCK_THREADS: dict[str, dict[str, Any]] = {}
_MOCK_MESSAGES: dict[str, list[dict[str, Any]]] = {}


class MockFolderCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    sort_order: int = 0


class MockFolderUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sort_order: int | None = None


class MockThreadCreateRequest(BaseModel):
    agent_mode: str = Field(default="general", max_length=64)
    title: str = Field(default="New Chat", max_length=255)
    folder_id: str | None = None


class MockThreadUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    folder_id: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


class MockBranchCreateRequest(BaseModel):
    content: str = Field(min_length=1)
    role: str = "user"
    metadata_json: dict[str, Any] = Field(default_factory=dict)


@app.get("/v1/folders")
async def mock_list_folders() -> JSONResponse:
    folders = sorted(
        _MOCK_FOLDERS.values(),
        key=lambda f: (int(f["sort_order"]), str(f["created_at"])),
    )
    return JSONResponse(status_code=200, content={"folders": folders})


@app.post("/v1/folders", status_code=201)
async def mock_create_folder(body: MockFolderCreateRequest) -> JSONResponse:
    now_iso = "2026-12-05T00:00:00Z"
    fid = str(uuid.uuid4())
    folder = {
        "folder_id": fid,
        "name": body.name,
        "sort_order": body.sort_order,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_FOLDERS[fid] = folder
    return JSONResponse(status_code=201, content=folder)


@app.patch("/v1/folders/{folder_id}")
async def mock_update_folder(folder_id: str, body: MockFolderUpdateRequest) -> JSONResponse:
    folder = _MOCK_FOLDERS.get(folder_id)
    if folder is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Folder not found"}},
        )
    if body.name is not None:
        folder["name"] = body.name
    if body.sort_order is not None:
        folder["sort_order"] = body.sort_order
    return JSONResponse(status_code=200, content=folder)


@app.delete("/v1/folders/{folder_id}")
async def mock_delete_folder(folder_id: str) -> JSONResponse:
    if folder_id not in _MOCK_FOLDERS:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Folder not found"}},
        )
    _MOCK_FOLDERS.pop(folder_id, None)
    for t in _MOCK_THREADS.values():
        if t.get("folder_id") == folder_id:
            t["folder_id"] = None
    return JSONResponse(status_code=200, content={"folder_id": folder_id, "deleted": True})


@app.get("/v1/threads")
async def mock_list_threads(
    folder_id: str | None = None,
    q: str | None = None,
    include_archived: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> JSONResponse:
    items = list(_MOCK_THREADS.values())
    if not include_archived:
        items = [t for t in items if t.get("archived_at") is None]
    if folder_id is not None:
        items = [t for t in items if t.get("folder_id") == folder_id]
    if q:
        needle = q.strip().lower()
        items = [
            t
            for t in items
            if needle in str(t.get("title", "")).lower()
            or any(
                needle in str(m.get("content", "")).lower()
                for m in _MOCK_MESSAGES.get(str(t["thread_id"]), [])
            )
        ]
    total = len(items)
    sliced = items[offset : offset + limit]
    return JSONResponse(
        status_code=200,
        content={"threads": sliced, "total": total, "limit": limit, "offset": offset},
    )


@app.post("/v1/threads", status_code=201)
async def mock_create_thread(body: MockThreadCreateRequest) -> JSONResponse:
    now_iso = "2026-12-05T00:00:00Z"
    tid = str(uuid.uuid4())
    thread = {
        "thread_id": tid,
        "folder_id": body.folder_id,
        "title": body.title,
        "agent_mode": body.agent_mode,
        "pinned": False,
        "archived_at": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_THREADS[tid] = thread
    _MOCK_MESSAGES[tid] = []
    return JSONResponse(status_code=201, content=thread)


@app.get("/v1/threads/{thread_id}")
async def mock_get_thread(thread_id: str) -> JSONResponse:
    thread = _MOCK_THREADS.get(thread_id)
    if thread is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Thread not found"}},
        )
    msgs = _MOCK_MESSAGES.get(thread_id, [])
    groups: dict[str, list[str]] = {}
    for m in msgs:
        key = str(m["parent_message_id"]) if m.get("parent_message_id") else "root"
        groups.setdefault(key, []).append(str(m["message_id"]))
    return JSONResponse(
        status_code=200,
        content={"thread": thread, "messages": msgs, "branch_groups": groups},
    )


@app.patch("/v1/threads/{thread_id}")
async def mock_update_thread(thread_id: str, body: MockThreadUpdateRequest) -> JSONResponse:
    thread = _MOCK_THREADS.get(thread_id)
    if thread is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Thread not found"}},
        )
    if body.title is not None:
        thread["title"] = body.title
    if "folder_id" in body.model_fields_set:
        thread["folder_id"] = body.folder_id
    if body.pinned is not None:
        thread["pinned"] = body.pinned
    if body.archived is not None:
        thread["archived_at"] = "2026-12-05T00:00:00Z" if body.archived else None
    return JSONResponse(status_code=200, content=thread)


@app.delete("/v1/threads/{thread_id}")
async def mock_delete_thread(thread_id: str) -> JSONResponse:
    if thread_id not in _MOCK_THREADS:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Thread not found"}},
        )
    _MOCK_THREADS.pop(thread_id, None)
    _MOCK_MESSAGES.pop(thread_id, None)
    return JSONResponse(status_code=200, content={"thread_id": thread_id, "deleted": True})


@app.post("/v1/threads/{thread_id}/messages/{message_id}/branch", status_code=201)
async def mock_branch_message(
    thread_id: str,
    message_id: str,
    body: MockBranchCreateRequest,
) -> JSONResponse:
    if thread_id not in _MOCK_THREADS:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Thread not found"}},
        )
    msgs = _MOCK_MESSAGES.setdefault(thread_id, [])
    target = next((m for m in msgs if m["message_id"] == message_id), None)
    if target is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Message not found"}},
        )
    new_msg = {
        "message_id": str(uuid.uuid4()),
        "thread_id": thread_id,
        "parent_message_id": target.get("parent_message_id"),
        "role": body.role,
        "content": body.content,
        "status": "completed",
        "provider_id": None,
        "model_id": None,
        "provider_error_code": None,
        "metadata_json": body.metadata_json,
        "created_at": "2026-12-05T00:00:00Z",
    }
    msgs.append(new_msg)
    return JSONResponse(status_code=201, content=new_msg)


# ---------------------------------------------------------------------------
# Sprint 4 Part A: Media Upload, Signed URL & Content Report contract stubs
# ---------------------------------------------------------------------------
_MOCK_MEDIA: dict[str, dict[str, Any]] = {}


class MockMediaReportRequest(BaseModel):
    reason: str = "unsafe_content"
    notes: str | None = None
    takedown_immediately: bool = True


@app.post("/v1/media/upload", status_code=202)
async def mock_media_upload() -> JSONResponse:
    aid = str(uuid.uuid4())
    now_iso = "2026-12-05T00:00:00Z"
    rec = {
        "asset_id": aid,
        "thread_id": None,
        "studio_type": "upload",
        "direction": "uploaded",
        "original_filename": "sample.png",
        "mime_type": "image/png",
        "byte_size": 64,
        "sha256_hex": "0" * 64,
        "scan_status": "clean",
        "provider_id": None,
        "model_id": None,
        "prompt_summary": None,
        "expires_at": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_MEDIA[aid] = rec
    return JSONResponse(status_code=202, content=rec)


@app.get("/v1/media/{asset_id}")
async def mock_media_get(asset_id: str) -> JSONResponse:
    rec = _MOCK_MEDIA.get(asset_id)
    if rec is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Asset not found"}},
        )
    return JSONResponse(status_code=200, content=rec)


@app.get("/v1/media/{asset_id}/download-url")
async def mock_media_download_url(asset_id: str, expires_in: int = 300) -> JSONResponse:
    rec = _MOCK_MEDIA.get(asset_id)
    if rec is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Asset not found"}},
        )
    if rec["scan_status"] == "deleted":
        return JSONResponse(
            status_code=410,
            content={"error": {"code": "ASSET_DELETED", "message": "Asset deleted"}},
        )
    clamped = max(30, min(expires_in, 900))
    return JSONResponse(
        status_code=200,
        content={
            "asset_id": asset_id,
            "download_url": f"https://r2.velqora.invalid/users/mock/{asset_id}?X-Amz-Expires={clamped}",
            "expires_in_seconds": clamped,
            "expires_at": "2026-12-05T00:05:00Z",
            "mime_type": rec["mime_type"],
            "original_filename": rec["original_filename"],
        },
    )


@app.delete("/v1/media/{asset_id}")
async def mock_media_delete(asset_id: str) -> JSONResponse:
    rec = _MOCK_MEDIA.get(asset_id)
    if rec is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Asset not found"}},
        )
    rec["scan_status"] = "deleted"
    return JSONResponse(status_code=200, content={"asset_id": asset_id, "deleted": True})


@app.post("/v1/media/{asset_id}/report", status_code=201)
async def mock_media_report(asset_id: str, body: MockMediaReportRequest) -> JSONResponse:
    rec = _MOCK_MEDIA.get(asset_id)
    if rec is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Asset not found"}},
        )
    if body.takedown_immediately:
        rec["scan_status"] = "deleted"
    return JSONResponse(
        status_code=201,
        content={
            "report_id": str(uuid.uuid4()),
            "asset_id": asset_id,
            "reason": body.reason,
            "notes": body.notes,
            "status": "taken_down" if body.takedown_immediately else "open",
            "taken_down": body.takedown_immediately,
            "created_at": "2026-12-05T00:00:00Z",
            "resolved_at": "2026-12-05T00:00:00Z" if body.takedown_immediately else None,
        },
    )


# ---------------------------------------------------------------------------
# Sprint 4 Part B: Deterministic Multimodal Provider Endpoints & Studio Stubs
# ---------------------------------------------------------------------------
_MOCK_PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
)
_MOCK_MP3_BYTES = b"ID3\x04\x00\x00\x00\x00\x00\x00\xff\xfb\x90\x64" + (b"\x00" * 64)
_MOCK_WAV_BYTES = (
    b"RIFF,\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
    b"\x40\x1f\x00\x00\x80>\x00\x00\x02\x00\x10\x00data\x08\x00\x00\x00"
    b"\x00\x00\x00\x00\x00\x00\x00\x00"
)
_MOCK_MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00\x00\x08mdat" + (
    b"\x00" * 32
)

_MOCK_VIDEO_JOBS: dict[str, dict[str, Any]] = {}
_MOCK_VIDEO_IDEMPOTENCY: dict[str, str] = {}


def _mock_provider_failure(scenario: str | None) -> Response | None:
    if scenario == "mock-429-rpm":
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "60"},
            content={"error": {"code": "rate_limit_rpm", "message": "Simulated 429 RPM limit."}},
        )
    if scenario == "mock-429-rpd":
        return JSONResponse(
            status_code=429,
            headers={"Retry-After": "86400", "X-Quota-Scope": "rpd"},
            content={"error": {"code": "quota_exhausted_rpd", "message": "Simulated 429 RPD."}},
        )
    if scenario == "mock-401":
        return JSONResponse(
            status_code=401,
            content={"error": {"code": "invalid_api_key", "message": "Simulated 401 key error."}},
        )
    if scenario == "mock-403":
        return JSONResponse(
            status_code=403,
            content={"error": {"code": "forbidden_api_key", "message": "Simulated 403 key error."}},
        )
    if scenario == "mock-503":
        return JSONResponse(
            status_code=503,
            headers={"Retry-After": "15"},
            content={"error": {"code": "provider_unavailable", "message": "Simulated 503 outage."}},
        )
    if scenario == "mock-redirect":
        return Response(
            status_code=302,
            headers={"Location": "https://evil.redirect.invalid/steal"},
        )
    if scenario == "mock-timeout":
        return JSONResponse(
            status_code=504,
            content={
                "error": {"code": "gateway_timeout", "message": "Simulated upstream timeout."}
            },
        )
    return None


class MockProviderImageRequest(BaseModel):
    model: str = "mock-image"
    prompt: str
    size: str = "1024x1024"
    response_format: str = "b64_json"


class MockProviderSpeechRequest(BaseModel):
    model: str = "mock-tts"
    input: str
    voice: str = "en-alloy"
    response_format: str = "mp3"


class MockProviderVideoRequest(BaseModel):
    model: str = "mock-video"
    prompt: str
    aspect_ratio: str = "16:9"
    duration_seconds: int = 5


@app.post("/v1/images/generations", response_model=None)
async def mock_provider_image_generations(
    body: MockProviderImageRequest,
    x_mock_scenario: str | None = Header(default=None),
) -> Response:
    err = _mock_provider_failure(x_mock_scenario)
    if err is not None:
        return err
    return JSONResponse(
        status_code=200,
        content={
            "created": int(time.time()),
            "data": [
                {
                    "b64_json": base64.b64encode(_MOCK_PNG_BYTES).decode("ascii"),
                    "revised_prompt": body.prompt[:500],
                }
            ],
        },
    )


@app.post("/v1/audio/transcriptions", response_model=None)
async def mock_provider_audio_transcriptions(
    x_mock_scenario: str | None = Header(default=None),
) -> Response:
    err = _mock_provider_failure(x_mock_scenario)
    if err is not None:
        return err
    return JSONResponse(
        status_code=200,
        content={
            "text": (
                "VELQORA mock studio transcript: finalize multimodal Image, Voice, and Async "
                "Video Studio pipelines and verify private R2 signed URLs."
            )
        },
    )


@app.post("/v1/audio/speech", response_model=None)
async def mock_provider_audio_speech(
    body: MockProviderSpeechRequest,
    x_mock_scenario: str | None = Header(default=None),
) -> Response:
    err = _mock_provider_failure(x_mock_scenario)
    if err is not None:
        return err
    if body.response_format.lower() == "wav":
        return Response(content=_MOCK_WAV_BYTES, media_type="audio/wav")
    return Response(content=_MOCK_MP3_BYTES, media_type="audio/mpeg")


@app.post("/v1/videos/generations", response_model=None)
async def mock_provider_video_generations(
    body: MockProviderVideoRequest,
    x_mock_scenario: str | None = Header(default=None),
) -> Response:
    del body
    err = _mock_provider_failure(x_mock_scenario)
    if err is not None:
        return err
    return JSONResponse(
        status_code=200,
        content={
            "created": int(time.time()),
            "data": [
                {
                    "b64_json": base64.b64encode(_MOCK_MP4_BYTES).decode("ascii"),
                }
            ],
        },
    )


class MockStudioEnhanceRequest(BaseModel):
    prompt: str
    style_preset: str | None = None
    aspect_ratio: str = "1:1"


class MockStudioImageGenerateRequest(BaseModel):
    prompt: str
    aspect_ratio: str = "1:1"
    style_preset: str | None = None
    model_id: str = "auto"


class MockStudioSttRequest(BaseModel):
    asset_id: str
    language: str | None = None
    summarize: bool = True
    model_id: str = "auto"


class MockStudioTtsRequest(BaseModel):
    text: str
    voice_id: str = "en-alloy"
    format: str = "mp3"
    model_id: str = "auto"


class MockStudioVideoJobRequest(BaseModel):
    prompt: str
    aspect_ratio: str = "16:9"
    duration_seconds: int = 5
    model_id: str = "auto"
    mode: str = "auto"
    fallback_to_storyboard: bool = True
    idempotency_key: str | None = None
    max_duration_seconds: int = 300
    acknowledge_free_quota_terms: bool = False


@app.post("/v1/studios/image/enhance-prompt")
async def mock_studio_enhance_prompt(body: MockStudioEnhanceRequest) -> JSONResponse:
    style_note = f", {body.style_preset} lighting and composition" if body.style_preset else ""
    return JSONResponse(
        status_code=200,
        content={
            "original_prompt": body.prompt,
            "enhanced_prompt": (
                f"{body.prompt}{style_note}, ultra-crisp cinematic detail, "
                f"framed for {body.aspect_ratio}"
            ),
            "provider_id": "groq",
            "model_id": "openai/gpt-oss-120b",
            "velqora_meta": {"provider_id": "groq", "model_id": "openai/gpt-oss-120b"},
        },
    )


@app.post("/v1/studios/image/generate", status_code=201)
async def mock_studio_image_generate(body: MockStudioImageGenerateRequest) -> JSONResponse:
    aid = str(uuid.uuid4())
    now_iso = "2026-12-08T00:00:00Z"
    rec = {
        "asset_id": aid,
        "thread_id": None,
        "studio_type": "image",
        "direction": "generated",
        "original_filename": f"velqora-image-{aid[:8]}.png",
        "mime_type": "image/png",
        "byte_size": len(_MOCK_PNG_BYTES),
        "sha256_hex": hashlib.sha256(_MOCK_PNG_BYTES).hexdigest(),
        "scan_status": "clean",
        "provider_id": "cloudflare-workers-ai",
        "model_id": "@cf/black-forest-labs/flux-1-schnell",
        "prompt_summary": body.prompt[:240],
        "expires_at": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_MEDIA[aid] = rec
    return JSONResponse(
        status_code=201,
        content={
            "asset_id": aid,
            "asset": rec,
            "download_url": f"https://r2.velqora.invalid/users/mock/{aid}?X-Amz-Expires=300",
            "expires_in_seconds": 300,
            "expires_at": "2026-12-08T00:05:00Z",
            "aspect_ratio": body.aspect_ratio,
            "style_preset": body.style_preset,
            "provider_id": "cloudflare-workers-ai",
            "model_id": "@cf/black-forest-labs/flux-1-schnell",
            "velqora_meta": {
                "provider_id": "cloudflare-workers-ai",
                "model_id": "@cf/black-forest-labs/flux-1-schnell",
            },
        },
    )


@app.post("/v1/studios/image/{asset_id}/variations", status_code=201)
async def mock_studio_image_variation(
    asset_id: str,
    body: MockStudioImageGenerateRequest | None = None,
) -> JSONResponse:
    src = _MOCK_MEDIA.get(asset_id)
    if src is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Asset not found"}},
        )
    prompt = body.prompt if body is not None else (src.get("prompt_summary") or "Variation")
    return await mock_studio_image_generate(MockStudioImageGenerateRequest(prompt=prompt))


@app.get("/v1/studios/image/gallery")
async def mock_studio_image_gallery(limit: int = 24, offset: int = 0) -> JSONResponse:
    images = [
        r
        for r in _MOCK_MEDIA.values()
        if r["studio_type"] == "image" and r["scan_status"] == "clean"
    ]
    page = images[offset : offset + limit]
    items = [
        {
            "asset_id": r["asset_id"],
            "asset": r,
            "download_url": f"https://r2.velqora.invalid/users/mock/{r['asset_id']}?X-Amz-Expires=300",
            "expires_in_seconds": 300,
            "expires_at": "2026-12-08T00:05:00Z",
            "aspect_ratio": "1:1",
            "style_preset": None,
            "provider_id": r["provider_id"] or "cloudflare-workers-ai",
            "model_id": r["model_id"] or "@cf/black-forest-labs/flux-1-schnell",
            "velqora_meta": None,
        }
        for r in page
    ]
    return JSONResponse(
        status_code=200,
        content={"items": items, "total": len(images), "limit": limit, "offset": offset},
    )


@app.post("/v1/studios/voice/stt")
async def mock_studio_voice_stt(body: MockStudioSttRequest) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "asset_id": body.asset_id,
            "transcript_asset_id": str(uuid.uuid4()),
            "transcript": "VELQORA mock studio transcript.",
            "summary": "Summary of uploaded audio clip." if body.summarize else None,
            "action_items": ["Verify multimodal endpoints"] if body.summarize else [],
            "language": body.language,
            "provider_id": "groq",
            "model_id": "whisper-large-v3-turbo",
            "summary_provider_id": "groq" if body.summarize else None,
            "summary_model_id": "openai/gpt-oss-120b" if body.summarize else None,
            "velqora_meta": {"provider_id": "groq", "model_id": "whisper-large-v3-turbo"},
        },
    )


@app.post("/v1/studios/voice/tts", status_code=201)
async def mock_studio_voice_tts(body: MockStudioTtsRequest) -> JSONResponse:
    aid = str(uuid.uuid4())
    fmt = "wav" if body.format == "wav" else "mp3"
    raw = _MOCK_WAV_BYTES if fmt == "wav" else _MOCK_MP3_BYTES
    mime = "audio/wav" if fmt == "wav" else "audio/mpeg"
    now_iso = "2026-12-08T00:00:00Z"
    rec = {
        "asset_id": aid,
        "thread_id": None,
        "studio_type": "audio_tts",
        "direction": "generated",
        "original_filename": f"velqora-tts-{aid[:8]}.{fmt}",
        "mime_type": mime,
        "byte_size": len(raw),
        "sha256_hex": hashlib.sha256(raw).hexdigest(),
        "scan_status": "clean",
        "provider_id": "groq",
        "model_id": "orpheus-v1-english",
        "prompt_summary": body.text[:240],
        "expires_at": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_MEDIA[aid] = rec
    return JSONResponse(
        status_code=201,
        content={
            "asset_id": aid,
            "asset": rec,
            "download_url": f"https://r2.velqora.invalid/users/mock/{aid}?X-Amz-Expires=300",
            "expires_in_seconds": 300,
            "expires_at": "2026-12-08T00:05:00Z",
            "format": fmt,
            "voice_id": body.voice_id,
            "provider_id": "groq",
            "model_id": "orpheus-v1-english",
            "velqora_meta": {"provider_id": "groq", "model_id": "orpheus-v1-english"},
        },
    )


@app.post("/v1/studios/video/jobs", status_code=202)
async def mock_studio_video_submit(
    body: MockStudioVideoJobRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JSONResponse:
    idem = idempotency_key or body.idempotency_key
    if not idem:
        return JSONResponse(
            status_code=422,
            content={
                "error": {"code": "MISSING_IDEMPOTENCY_KEY", "message": "Idempotency-Key required"}
            },
        )
    if idem in _MOCK_VIDEO_IDEMPOTENCY:
        existing = _MOCK_VIDEO_JOBS[_MOCK_VIDEO_IDEMPOTENCY[idem]]
        return JSONResponse(status_code=200, content=existing)
    jid = str(uuid.uuid4())
    now_iso = "2026-12-08T00:00:00Z"
    is_sb = body.mode == "storyboard"
    job: dict[str, Any] = {
        "job_id": jid,
        "status": "succeeded" if is_sb else "queued",
        "mode": "storyboard" if is_sb else "video",
        "progress_pct": 100 if is_sb else 0,
        "prompt_summary": body.prompt[:240],
        "aspect_ratio": body.aspect_ratio,
        "retry_count": 0,
        "max_retries": 2,
        "max_duration_seconds": body.max_duration_seconds,
        "asset_id": None,
        "download_url": None,
        "expires_in_seconds": None,
        "frames": [],
        "provider_id": None,
        "model_id": None,
        "error_code": None,
        "error_message": None,
        "velqora_meta": None,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_VIDEO_JOBS[jid] = job
    _MOCK_VIDEO_IDEMPOTENCY[idem] = jid
    return JSONResponse(status_code=200 if is_sb else 202, content=job)


@app.get("/v1/studios/video/jobs/{job_id}")
async def mock_studio_video_poll(job_id: str) -> JSONResponse:
    job = _MOCK_VIDEO_JOBS.get(job_id)
    if job is None:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Job not found"}},
        )
    return JSONResponse(status_code=200, content=job)


# ---------------------------------------------------------------------------
# Sprint 5 Part A: Deterministic Embeddings, Rerank & Deep Research RAG Stubs
# ---------------------------------------------------------------------------
_MOCK_EMBED_DIM = 768
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _deterministic_embed_768(text: str) -> list[float]:
    """Produce a deterministic L2-normalized 768-dim semantic hash vector for local/test RAG."""
    vec = [0.0] * _MOCK_EMBED_DIM
    tokens = _TOKEN_RE.findall(text.lower())
    if not tokens:
        vec[0] = 1.0
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % _MOCK_EMBED_DIM
        sign = 1.0 if (digest[2] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        vec[0] = 1.0
        return vec
    return [round(v / norm, 6) for v in vec]


class MockEmbeddingRequest(BaseModel):
    model: str = "gemini-embedding-001"
    input: str | list[str]


class MockRerankRequest(BaseModel):
    model: str = "jina-reranker-v2"
    query: str
    documents: list[str]
    top_n: int | None = None


@app.post("/v1/embeddings", response_model=None)
async def mock_provider_embeddings(
    body: MockEmbeddingRequest,
    x_mock_scenario: str | None = Header(default=None),
) -> Response:
    err = _mock_provider_failure(x_mock_scenario)
    if err is not None:
        return err
    texts = [body.input] if isinstance(body.input, str) else list(body.input)
    return JSONResponse(
        status_code=200,
        content={
            "object": "list",
            "model": body.model,
            "data": [
                {
                    "object": "embedding",
                    "index": idx,
                    "embedding": _deterministic_embed_768(item),
                }
                for idx, item in enumerate(texts)
            ],
            "usage": {"prompt_tokens": sum(max(1, len(t) // 4) for t in texts)},
        },
    )


@app.post("/v1/rerank", response_model=None)
async def mock_provider_rerank(
    body: MockRerankRequest,
    x_mock_scenario: str | None = Header(default=None),
) -> Response:
    err = _mock_provider_failure(x_mock_scenario)
    if err is not None:
        return err
    q_tokens = set(_TOKEN_RE.findall(body.query.lower()))
    scored: list[dict[str, Any]] = []
    for idx, doc in enumerate(body.documents):
        d_tokens = set(_TOKEN_RE.findall(doc.lower()))
        overlap = len(q_tokens & d_tokens)
        score = round(overlap / max(1, len(q_tokens)), 4) if q_tokens else 0.5
        scored.append({"index": idx, "relevance_score": score})
    scored.sort(key=lambda r: (-r["relevance_score"], r["index"]))
    if body.top_n is not None and body.top_n > 0:
        scored = scored[: body.top_n]
    return JSONResponse(
        status_code=200,
        content={"model": body.model, "results": scored},
    )


_MOCK_RAG_DOCS: dict[str, dict[str, Any]] = {}


class MockRagIngestRequest(BaseModel):
    asset_id: str
    thread_id: str | None = None
    title: str | None = None


class MockRagQueryRequest(BaseModel):
    query: str
    document_ids: list[str] | None = None
    mode: str = "synthesis"
    top_k: int = 6


@app.post("/v1/agents/research/documents", status_code=201)
async def mock_rag_ingest(body: MockRagIngestRequest) -> JSONResponse:
    did = str(uuid.uuid4())
    now_iso = "2026-12-09T00:00:00Z"
    doc = {
        "document_id": did,
        "asset_id": body.asset_id,
        "thread_id": body.thread_id,
        "title": body.title or "Untitled Document",
        "mime_type": "application/pdf",
        "page_count": 2,
        "chunk_count": 3,
        "embedding_provider": "google-ai-studio",
        "embedding_model": "gemini-embedding-001",
        "status": "ready",
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    _MOCK_RAG_DOCS[did] = doc
    return JSONResponse(status_code=201, content=doc)


@app.get("/v1/agents/research/documents")
async def mock_rag_list_documents() -> JSONResponse:
    docs = list(_MOCK_RAG_DOCS.values())
    return JSONResponse(status_code=200, content={"documents": docs, "total": len(docs)})


@app.delete("/v1/agents/research/documents/{document_id}")
async def mock_rag_delete_document(document_id: str) -> JSONResponse:
    if document_id not in _MOCK_RAG_DOCS:
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "HTTP_404", "message": "Document not found"}},
        )
    del _MOCK_RAG_DOCS[document_id]
    return JSONResponse(status_code=200, content={"document_id": document_id, "deleted": True})


@app.post("/v1/agents/research/query")
async def mock_rag_query(body: MockRagQueryRequest) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "answer": f"Mock synthesis for '{body.query[:100]}' [1].",
            "mode": body.mode,
            "citations": [
                {
                    "citation_index": 1,
                    "document_id": str(uuid.uuid4()),
                    "document_title": "Sample Paper.pdf",
                    "page_number": 1,
                    "section_heading": "Executive Summary",
                    "excerpt": "Mock excerpt supporting the synthesis.",
                    "similarity_score": 0.91,
                }
            ],
            "comparison_matrix": None,
            "routing_meta": {
                "embedding_provider": "google-ai-studio",
                "embedding_model": "gemini-embedding-001",
                "rerank_provider": None,
                "rerank_model": None,
                "synthesis_provider": "google-ai-studio",
                "synthesis_model": "gemini-3.8-flash",
                "provider_terms": None,
                "failover_events": [],
            },
        },
    )


# ---------------------------------------------------------------------------
# Sprint 5 Part B: Data & Excel Analyst + Council Agent Contract Stubs
# ---------------------------------------------------------------------------
class MockDataAnalyzeRequest(BaseModel):
    asset_id: str
    prompt: str


class MockCouncilQueryRequest(BaseModel):
    prompt: str
    panel_size: int = 3


@app.post("/v1/agents/data/analyze")
async def mock_data_analyze(body: MockDataAnalyzeRequest) -> JSONResponse:
    cleaned_id = str(uuid.uuid4())
    return JSONResponse(
        status_code=200,
        content={
            "asset_id": body.asset_id,
            "schema_profile": {
                "filename": "dataset.csv",
                "row_count": 3,
                "column_count": 2,
                "columns": [
                    {
                        "name": "quarter",
                        "dtype": "string",
                        "null_count": 0,
                        "sample_values": ["Q1", "Q2", "Q3"],
                    },
                    {
                        "name": "revenue",
                        "dtype": "number",
                        "null_count": 0,
                        "sample_values": [100.0, 145.0, 190.0],
                    },
                ],
                "sample_rows": [{"quarter": "Q1", "revenue": 100.0}],
            },
            "summary": {"headline": "Mock tabular summary", "row_count": 3, "cleaned_rows": 3},
            "charts": [
                {
                    "chart_id": "chart-1",
                    "title": "revenue by quarter",
                    "chart_type": "bar",
                    "x_key": "quarter",
                    "y_keys": ["revenue"],
                    "data": [
                        {"quarter": "Q1", "revenue": 100.0},
                        {"quarter": "Q2", "revenue": 145.0},
                    ],
                }
            ],
            "cleaned_asset_id": cleaned_id,
            "cleaned_download_url": (
                f"https://r2.velqora.invalid/users/mock/{cleaned_id}/cleaned.xlsx?X-Amz-Expires=300"
            ),
            "cleaned_expires_in_seconds": 300,
            "execution_ms": 42,
            "sandbox_backend": "mock",
            "routing_meta": {"provider_id": "groq", "model_id": "openai/gpt-oss-120b"},
        },
    )


@app.post("/v1/agents/council/query")
async def mock_council_query(body: MockCouncilQueryRequest) -> JSONResponse:
    del body
    return JSONResponse(
        status_code=200,
        content={
            "responses": [
                {
                    "slot": 1,
                    "provider_id": "groq",
                    "model_id": "openai/gpt-oss-120b",
                    "status": "ok",
                    "content": "Groq panel analysis.",
                    "latency_ms": 110,
                    "error_message": None,
                },
                {
                    "slot": 2,
                    "provider_id": "google-ai-studio",
                    "model_id": "gemini-3.8-flash",
                    "status": "ok",
                    "content": "Gemini panel analysis.",
                    "latency_ms": 135,
                    "error_message": None,
                },
                {
                    "slot": 3,
                    "provider_id": "zai",
                    "model_id": "glm-4.7-flash",
                    "status": "ok",
                    "content": "Z.ai panel analysis.",
                    "latency_ms": 160,
                    "error_message": None,
                },
            ],
            "judge": {
                "provider_id": "google-ai-studio",
                "model_id": "gemini-3.8-flash",
                "synthesis": "Unified council consensus across all 3 models.",
                "consensus_highlights": ["All 3 models agree on core recommendation."],
                "disagreements": [],
            },
            "routing_meta": {"panel_count": 3, "successful_panel_count": 3},
        },
    )


class MockVirtualKeyCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["chat.completions", "models.read"])
    allowed_agent_modes: list[str] | None = None
    rpm_limit: int = Field(default=60, ge=1, le=6000)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)


class MockRoutingSettingsPatchRequest(BaseModel):
    allow_paid_escalation: bool | None = None
    privacy_shield: bool | None = None


_MOCK_ROUTING_PREFS: dict[str, bool] = {
    "allow_paid_escalation": False,
    "privacy_shield": False,
}


@app.get("/v1/virtual-keys")
async def mock_list_virtual_keys() -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "virtual_keys": [
                {
                    "virtual_key_id": "00000000-0000-4000-8000-000000000001",
                    "name": "Local CLI Key",
                    "key_prefix": "uah_mock01",
                    "scopes": ["chat.completions", "models.read"],
                    "allowed_agent_modes": None,
                    "rpm_limit": 60,
                    "expires_at": None,
                    "last_used_at": None,
                    "revoked_at": None,
                    "status": "active",
                    "created_at": "2026-12-09T00:00:00Z",
                }
            ]
        },
    )


@app.post("/v1/virtual-keys")
async def mock_create_virtual_key(body: MockVirtualKeyCreateRequest) -> JSONResponse:
    vk_id = str(uuid.uuid4())
    raw_token = f"uah_mock_{uuid.uuid4().hex}"
    return JSONResponse(
        status_code=201,
        content={
            "virtual_key_id": vk_id,
            "name": body.name,
            "key_prefix": raw_token[:10],
            "token": raw_token,
            "secret_shown_once": True,
            "scopes": body.scopes,
            "allowed_agent_modes": body.allowed_agent_modes,
            "rpm_limit": body.rpm_limit,
            "expires_at": None,
            "status": "active",
            "created_at": "2026-12-09T00:00:00Z",
        },
    )


@app.delete("/v1/virtual-keys/{virtual_key_id}")
async def mock_revoke_virtual_key(virtual_key_id: str) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "virtual_key_id": virtual_key_id,
            "status": "revoked",
            "revoked_at": "2026-12-09T00:05:00Z",
        },
    )


@app.get("/v1/settings/routing")
async def mock_get_routing_settings() -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "allow_paid_escalation": _MOCK_ROUTING_PREFS["allow_paid_escalation"],
            "privacy_shield": _MOCK_ROUTING_PREFS["privacy_shield"],
            "updated_at": "2026-12-09T00:00:00Z",
        },
    )


@app.patch("/v1/settings/routing")
async def mock_patch_routing_settings(body: MockRoutingSettingsPatchRequest) -> JSONResponse:
    if body.allow_paid_escalation is not None:
        _MOCK_ROUTING_PREFS["allow_paid_escalation"] = body.allow_paid_escalation
    if body.privacy_shield is not None:
        _MOCK_ROUTING_PREFS["privacy_shield"] = body.privacy_shield
    return JSONResponse(
        status_code=200,
        content={
            "allow_paid_escalation": _MOCK_ROUTING_PREFS["allow_paid_escalation"],
            "privacy_shield": _MOCK_ROUTING_PREFS["privacy_shield"],
            "updated_at": "2026-12-09T00:05:00Z",
        },
    )


class MockAccountDeleteRequest(BaseModel):
    confirm_phrase: str


class MockAdminSuspendRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class MockKillSwitchUpdateRequest(BaseModel):
    global_decrypt_disabled: bool = False
    disabled_providers: list[str] = Field(default_factory=list)
    reason: str = Field(min_length=1, max_length=500)


_MOCK_KILL_SWITCH_STATE: dict[str, Any] = {
    "global_decrypt_disabled": False,
    "disabled_providers": [],
    "reason": "nominal",
    "updated_at": "2026-12-10T00:00:00Z",
}


@app.post("/v1/account/export")
async def mock_account_export() -> Response:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "profile.json", json.dumps({"user_id": "mock-user", "email": "mock@example.com"})
        )
        zf.writestr("keys_metadata.json", json.dumps([]))
        zf.writestr("conversations.json", json.dumps({"folders": [], "threads": []}))
        zf.writestr("documents.json", json.dumps([]))
        zf.writestr("media_assets.json", json.dumps([]))
        zf.writestr("virtual_keys.json", json.dumps([]))
        zf.writestr("audit_log.json", json.dumps([]))
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="velqora-gdpr-export.zip"'},
    )


@app.post("/v1/account/delete")
async def mock_account_delete(body: MockAccountDeleteRequest) -> JSONResponse:
    if body.confirm_phrase != "DELETE MY ACCOUNT":
        return JSONResponse(
            status_code=400,
            content={
                "error": {"code": "INVALID_CONFIRMATION", "message": "Invalid confirmation phrase"}
            },
        )
    return JSONResponse(
        status_code=200,
        content={
            "deleted": True,
            "shredded_keys_count": 2,
            "purged_r2_objects": 1,
            "revoked_sessions": 1,
            "audit_event": "crypto_shred_account",
        },
    )


@app.post("/v1/admin/users/{user_id}/suspend")
async def mock_admin_suspend_user(user_id: str, body: MockAdminSuspendRequest) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "user_id": user_id,
            "is_active": False,
            "suspended": True,
            "revoked_sessions": 1,
            "reason": body.reason,
            "updated_at": "2026-12-10T00:00:00Z",
        },
    )


@app.post("/v1/admin/users/{user_id}/unsuspend")
async def mock_admin_unsuspend_user(user_id: str, body: MockAdminSuspendRequest) -> JSONResponse:
    return JSONResponse(
        status_code=200,
        content={
            "user_id": user_id,
            "is_active": True,
            "suspended": False,
            "revoked_sessions": 0,
            "reason": body.reason,
            "updated_at": "2026-12-10T00:00:00Z",
        },
    )


@app.get("/v1/admin/kill-switch")
async def mock_admin_get_kill_switch() -> JSONResponse:
    return JSONResponse(status_code=200, content=_MOCK_KILL_SWITCH_STATE)


@app.post("/v1/admin/kill-switch")
async def mock_admin_set_kill_switch(body: MockKillSwitchUpdateRequest) -> JSONResponse:
    _MOCK_KILL_SWITCH_STATE.update(
        {
            "global_decrypt_disabled": body.global_decrypt_disabled,
            "disabled_providers": list(body.disabled_providers),
            "reason": body.reason,
            "updated_at": "2026-12-10T00:05:00Z",
        }
    )
    return JSONResponse(status_code=200, content=_MOCK_KILL_SWITCH_STATE)
