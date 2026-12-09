"""Data & Excel Analyst Agent API: Quarantine-Gated Profiling & Zone 5 Sandbox (Zone 3 / 5)."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.media_repository import MediaRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.registry import ProviderMetadata
from ..gateway.router import UserActiveKey, evaluate_tier1_workspace_gate
from ..sandbox.profiler import (
    TabularParseError,
    build_minimal_xlsx_bytes,
    parse_tabular_rows,
    profile_tabular_asset,
)
from ..sandbox.runner import SandboxExecutionError, SandboxRunner
from ..sandbox.validator import SandboxValidationError
from ..storage.r2_client import DEFAULT_SIGNED_URL_TTL_SECONDS, R2StorageClient
from .deps import (
    AuthenticatedSession,
    get_cfg,
    get_chat_executor,
    get_media_repo,
    get_mfa_verified_session,
    get_provider_catalog,
    get_r2_storage,
    get_repo,
    get_sandbox_runner,
)

router = APIRouter(prefix="/v1/agents/data", tags=["Data & Excel Analyst (Zone 3 / Zone 5)"])

CLEANED_XLSX_TTL_DAYS = 14
ALLOWED_TABULAR_MIMES = frozenset(
    {
        "text/csv",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
)
ALLOWED_TABULAR_EXTS = (".csv", ".xlsx")
_CODE_FENCE_RE = re.compile(r"```(?:python)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)

DATA_CODEGEN_SYSTEM_PROMPT = (
    "You are VELQORA's Data & Excel Analyst. Write a safe, self-contained Python script using "
    "only stdlib (`csv`, `json`, `math`, `statistics`, `zipfile`, `xml.etree.ElementTree`) or "
    "`pandas`/`openpyxl` that reads `/work/input/<filename>`, cleans nulls/whitespace, writes "
    "summary metrics and Recharts-compatible chart specs to `/work/output/result.json`, and "
    "writes the cleaned dataset to `/work/output/cleaned.xlsx`. Return ONLY a single ```python "
    "code block."
)


class DataAnalyzeRequest(BaseModel):
    asset_id: str = Field(min_length=1, max_length=64)
    prompt: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = None
    privacy_shield: bool = False
    allow_paid_escalation: bool = False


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


def _extract_python_code(raw_llm: str) -> str | None:
    m = _CODE_FENCE_RE.search(raw_llm or "")
    if m and m.group(1).strip():
        return m.group(1).strip()
    return None


def _build_safe_fallback_script(
    *,
    headers: list[str],
    rows: list[dict[str, Any]],
    prompt: str,
) -> str:
    """Build an AST-safe, stdlib-only analysis script generating result.json & cleaned.xlsx."""
    safe_headers = json.dumps(headers)
    safe_rows = json.dumps(rows)
    safe_prompt = json.dumps(redact_string(prompt)[:200])
    # Embed valid pre-cleaned XLSX builder using stdlib zipfile so subprocess & Docker both work
    xlsx_template_bytes = build_minimal_xlsx_bytes(
        headers,
        [[r.get(h) for h in headers] for r in rows if any(r.get(h) is not None for h in headers)],
    )
    xlsx_hex = xlsx_template_bytes.hex()

    return f"""import json
import statistics

HEADERS = {safe_headers}
ROWS = {safe_rows}
PROMPT = {safe_prompt}

cleaned_rows = [r for r in ROWS if any(v is not None for v in r.values())]
numeric_cols = []
categorical_cols = []
col_stats = {{}}

for h in HEADERS:
    vals = [r.get(h) for r in cleaned_rows if r.get(h) is not None]
    nums = [float(v) for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
    if vals and len(nums) == len(vals):
        numeric_cols.append(h)
        col_stats[h] = {{
            "count": len(nums),
            "sum": round(sum(nums), 4),
            "mean": round(statistics.mean(nums), 4),
            "min": round(min(nums), 4),
            "max": round(max(nums), 4),
        }}
    else:
        categorical_cols.append(h)

charts = []
if numeric_cols:
    x_key = categorical_cols[0] if categorical_cols else "row_index"
    y_keys = numeric_cols[:3]
    series = []
    for idx, r in enumerate(cleaned_rows[:25], start=1):
        pt = {{x_key: r.get(x_key) if x_key != "row_index" else f"Row {{idx}}"}}
        for yk in y_keys:
            pt[yk] = r.get(yk, 0)
        series.append(pt)
    charts.append({{
        "chart_id": "chart-1",
        "title": f"{{', '.join(y_keys)}} by {{x_key}}",
        "chart_type": "bar",
        "x_key": x_key,
        "y_keys": y_keys,
        "data": series,
    }})

result_obj = {{
    "summary": {{
        "headline": f"Analyzed {{len(cleaned_rows)}} cleaned rows across {{len(HEADERS)}} columns.",
        "prompt": PROMPT,
        "row_count": len(ROWS),
        "cleaned_rows": len(cleaned_rows),
        "dropped_empty_rows": len(ROWS) - len(cleaned_rows),
        "numeric_stats": col_stats,
    }},
    "charts": charts,
}}

with open("/work/output/result.json", "w", encoding="utf-8") as f_res:
    json.dump(result_obj, f_res)

with open("/work/output/cleaned.xlsx", "wb") as f_xlsx:
    f_xlsx.write(bytes.fromhex("{xlsx_hex}"))
"""


@router.post("/analyze")
async def analyze_tabular_data(
    body: DataAnalyzeRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    chat_executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    sandbox_runner: Annotated[SandboxRunner, Depends(get_sandbox_runner)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Profile clean CSV/XLSX, run air-gapped Zone 5 sandbox analysis, and store cleaned.xlsx."""
    req_id = _req_id(x_request_id)
    rows_meta = await repo.list_key_metadata(auth.user.user_id)
    user_keys = [
        UserActiveKey(key_id=r.key_id, provider_id=r.provider_id, status=r.status)
        for r in rows_meta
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
                        "to unlock the Data & Excel Analyst."
                    ),
                    "required_tier1_keys": gate.required_tier1_count,
                    "active_tier1_keys": gate.active_tier1_count,
                    "request_id": req_id,
                }
            },
        )

    # Invariant #2: Quarantined Input Gate — verify ownership + scan_status == "clean" pre-R2!
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=body.asset_id)
    if asset is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "ASSET_NOT_FOUND",
                    "message": "Uploaded tabular asset not found",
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
                    "message": "Spreadsheet upload is still pending ClamAV malware verification",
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
                    "message": "Spreadsheet asset has been deleted",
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
                    "message": "Spreadsheet failed malware verification and cannot be analyzed",
                    "scan_status": asset.scan_status,
                    "request_id": req_id,
                }
            },
        )

    mime_low = asset.mime_type.strip().lower()
    fname_low = asset.original_filename.strip().lower()
    if mime_low not in ALLOWED_TABULAR_MIMES and not fname_low.endswith(ALLOWED_TABULAR_EXTS):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "UNSUPPORTED_TABULAR_FORMAT",
                    "message": "Data & Excel Analyst supports .csv and .xlsx files only",
                    "request_id": req_id,
                }
            },
        )

    raw_bytes = await r2_storage.get_object_bytes(object_key=asset.object_key)
    if raw_bytes is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "TABULAR_OBJECT_MISSING",
                    "message": "Spreadsheet bytes are unavailable in private storage",
                    "request_id": req_id,
                }
            },
        )

    try:
        headers, parsed_rows = parse_tabular_rows(
            filename=asset.original_filename,
            mime_type=asset.mime_type,
            data=raw_bytes,
        )
        schema_profile = profile_tabular_asset(
            filename=asset.original_filename,
            mime_type=asset.mime_type,
            data=raw_bytes,
        )
    except TabularParseError as exc:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "TABULAR_PARSE_ERROR",
                    "message": redact_string(str(exc)),
                    "request_id": req_id,
                }
            },
        )

    scenarios = _parse_mock_scenarios(cfg, x_mock_provider_scenarios)
    codegen_prompt = (
        f"Dataset filename: {asset.original_filename}\n"
        f"Schema profile: {json.dumps(schema_profile)}\n"
        f"User analysis request: {body.prompt.strip()}"
    )

    try:
        llm_res = await chat_executor.execute_completion(
            user_id=auth.user.user_id,
            user_keys=user_keys,
            model="auto",
            messages=[
                ChatMessage(role="system", content=DATA_CODEGEN_SYSTEM_PROMPT),
                ChatMessage(role="user", content=codegen_prompt),
            ],
            agent_mode="data_analyst",
            privacy_shield=body.privacy_shield,
            allow_paid_escalation=body.allow_paid_escalation,
            temperature=0.1,
            max_tokens=1200,
            request_id=req_id,
            mock_scenarios=scenarios,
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

    fallback_script = _build_safe_fallback_script(
        headers=headers,
        rows=parsed_rows,
        prompt=body.prompt,
    )
    candidate_script = _extract_python_code(llm_res.completion.content) or fallback_script
    repair_attempted = False

    try:
        exec_res = await sandbox_runner.execute(
            script_source=candidate_script,
            input_filename=asset.original_filename,
            input_bytes=raw_bytes,
        )
    except (SandboxValidationError, SandboxExecutionError) as first_err:
        # Bounded 1-retry repair loop (scrubbing paths/secrets before feedback)
        repair_attempted = True
        scrubbed_err = redact_string(str(first_err))[:400]
        try:
            repair_res = await chat_executor.execute_completion(
                user_id=auth.user.user_id,
                user_keys=user_keys,
                model="auto",
                messages=[
                    ChatMessage(role="system", content=DATA_CODEGEN_SYSTEM_PROMPT),
                    ChatMessage(role="user", content=codegen_prompt),
                    ChatMessage(
                        role="user",
                        content=f"Previous script failed with: {scrubbed_err}. Fix it cleanly.",
                    ),
                ],
                agent_mode="data_analyst",
                privacy_shield=body.privacy_shield,
                allow_paid_escalation=body.allow_paid_escalation,
                temperature=0.1,
                max_tokens=1200,
                request_id=f"{req_id}-repair",
                mock_scenarios=scenarios,
            )
            repaired_script = _extract_python_code(repair_res.completion.content) or fallback_script
        except ChatExecutionExhaustedError:
            repaired_script = fallback_script

        try:
            exec_res = await sandbox_runner.execute(
                script_source=repaired_script,
                input_filename=asset.original_filename,
                input_bytes=raw_bytes,
            )
        except (SandboxValidationError, SandboxExecutionError) as second_err:
            return JSONResponse(
                status_code=422,
                content={
                    "error": {
                        "code": "SANDBOX_EXECUTION_FAILED",
                        "message": redact_string(str(second_err)),
                        "request_id": req_id,
                    }
                },
            )

    cleaned_asset_id = str(uuid.uuid4())
    cleaned_filename = "cleaned.xlsx"
    cleaned_mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    cleaned_key = await r2_storage.put_private_user_object(
        user_id=auth.user.user_id,
        asset_id=cleaned_asset_id,
        filename=cleaned_filename,
        data=exec_res.cleaned_xlsx_bytes,
        content_type=cleaned_mime,
    )
    await media_repo.create_asset(
        asset_id=cleaned_asset_id,
        user_id=auth.user.user_id,
        thread_id=body.thread_id or asset.thread_id,
        studio_type="upload",
        direction="generated",
        object_key=cleaned_key,
        original_filename=cleaned_filename,
        mime_type=cleaned_mime,
        byte_size=len(exec_res.cleaned_xlsx_bytes),
        sha256_hex=hashlib.sha256(exec_res.cleaned_xlsx_bytes).hexdigest(),
        scan_status="clean",
        provider_id=llm_res.meta.provider_id,
        model_id=llm_res.meta.model_id,
        prompt_summary=redact_string(body.prompt.strip()[:300]),
        expires_at=datetime.now(UTC) + timedelta(days=CLEANED_XLSX_TTL_DAYS),
    )
    signed_url, ttl_sec, _ = await r2_storage.generate_presigned_get_url(
        object_key=cleaned_key,
        expires_in=DEFAULT_SIGNED_URL_TTL_SECONDS,
        content_type=cleaned_mime,
    )

    summary = exec_res.result_json.get("summary") or {}
    charts = exec_res.result_json.get("charts") or []
    routing_meta = llm_res.meta.to_dict()
    routing_meta["repair_attempted"] = repair_attempted

    return JSONResponse(
        status_code=200,
        content={
            "asset_id": asset.asset_id,
            "schema_profile": schema_profile,
            "summary": summary,
            "charts": charts,
            "cleaned_asset_id": cleaned_asset_id,
            "cleaned_download_url": signed_url,
            "cleaned_expires_in_seconds": ttl_sec,
            "execution_ms": exec_res.execution_ms,
            "sandbox_backend": exec_res.backend,
            "routing_meta": routing_meta,
        },
    )
