"""Deterministic OpenAI-compatible Mock Provider Server for routing & recovery testing."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator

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
