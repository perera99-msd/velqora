"""Council / Consensus Agent API: 3-Model Parallel Fan-Out + 4th Judge Synthesis (Zone 3)."""

from __future__ import annotations

import json
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..gateway.council import CouncilExecutor, InsufficientCouncilProvidersError
from ..gateway.executor import ChatExecutionExhaustedError
from ..gateway.registry import ProviderMetadata
from ..gateway.router import UserActiveKey, evaluate_tier1_workspace_gate
from .deps import (
    AuthenticatedSession,
    get_cfg,
    get_council_executor,
    get_mfa_verified_session,
    get_provider_catalog,
    get_repo,
)

router = APIRouter(prefix="/v1/agents/council", tags=["Council / Consensus Agent (Zone 3)"])


class CouncilQueryRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=8000)
    system_prompt: str | None = Field(default=None, max_length=2000)
    privacy_shield: bool = False
    allow_paid_escalation: bool = False
    panel_size: int = Field(default=3, ge=2, le=3)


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


@router.post("/query")
async def query_council_agent(
    body: CouncilQueryRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    council: Annotated[CouncilExecutor, Depends(get_council_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Fan out prompt concurrently to up to 3 distinct healthy providers + 4th Judge synthesis."""
    req_id = _req_id(x_request_id)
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
                        "to unlock Council Mode."
                    ),
                    "required_tier1_keys": gate.required_tier1_count,
                    "active_tier1_keys": gate.active_tier1_count,
                    "request_id": req_id,
                }
            },
        )

    try:
        result = await council.execute_council(
            user_id=auth.user.user_id,
            prompt=body.prompt,
            system_prompt=body.system_prompt,
            active_keys=user_keys,
            request_id=req_id,
            panel_size=body.panel_size,
            privacy_shield=body.privacy_shield,
            allow_paid_escalation=body.allow_paid_escalation,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except InsufficientCouncilProvidersError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                }
            },
        )
    except ChatExecutionExhaustedError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                }
            },
        )

    return JSONResponse(
        status_code=200,
        content={
            "responses": [r.to_dict() for r in result.responses],
            "judge": result.judge.to_dict(),
            "routing_meta": result.routing_meta,
        },
    )
