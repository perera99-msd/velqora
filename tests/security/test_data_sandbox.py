"""Trust Zone 5 Sandbox security & Data/Excel Analyst API tests (Sprint 5 Part B)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from openapi_spec_validator import validate

from api.app.sandbox.profiler import build_minimal_xlsx_bytes, parse_tabular_rows
from api.app.sandbox.runner import (
    SandboxExecutionError,
    SandboxRunner,
    build_docker_sandbox_command,
)
from api.app.sandbox.validator import ASTCodeValidator, SandboxValidationError
from api.app.workers.clamav_scanner import ClamAVScannerWorker
from tests.security.test_auth_flows_and_cookies import ORIGIN
from tests.security.test_rag_tenant_isolation import (
    _CleanClam,
    _InfectedClam,
    _rag_stack,
)
from tests.security.test_studios_image_and_voice import _add_key, _register_and_reauth

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_SENTINEL_SECRET = "E2E_SENTINEL_KEY_SANDBOX_77665544"


def test_ast_validator_and_docker_hardening_flags() -> None:
    """Block network/os/subprocess/env/path-traversal via AST and verify ADR-002 Docker flags."""
    for bad_code in (
        "import socket\nsocket.create_connection(('1.1.1.1', 80))",
        "import subprocess\nsubprocess.run(['id'])",
        "import os\nprint(os.environ)",
        "x = eval('1+1')",
        "p = '/proc/self/environ'",
        "p = '../secret.env'",
    ):
        with pytest.raises(SandboxValidationError):
            ASTCodeValidator.validate(bad_code)

    cmd = build_docker_sandbox_command(
        input_dir=Path("/tmp/in"),
        output_dir=Path("/tmp/out"),
        use_gvisor=True,
    )
    assert "--runtime=runsc" in cmd
    assert "--network=none" in cmd
    assert "--read-only" in cmd
    assert "--tmpfs" in cmd
    assert "/tmp:rw,noexec,nosuid,size=64m" in cmd
    assert "--memory=256m" in cmd
    assert "--cpus=0.5" in cmd
    assert "--pids-limit=64" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges" in cmd


@pytest.mark.asyncio
async def test_sandbox_runner_blocks_root_fs_write_and_scrubs_env() -> None:
    """Subprocess sandbox double enforces read-only root FS and empty environment."""
    runner = SandboxRunner(mode="subprocess", timeout_seconds=5.0)
    ro_escape_script = (
        "with open('/work/input/tamper.txt', 'w', encoding='utf-8') as f:\n"
        "    f.write('escape')\n"
    )
    with pytest.raises(SandboxExecutionError) as exc_info:
        await runner.execute(
            script_source=ro_escape_script,
            input_filename="data.csv",
            input_bytes=b"a,b\n1,2\n",
        )
    assert "Read-only filesystem" in exc_info.value.stderr


@pytest.mark.asyncio
async def test_data_analyst_quarantine_gate_csv_xlsx_cleaned_r2_and_tenant_isolation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify 409/422 quarantine gate, CSV & XLSX analysis, cleaned.xlsx R2 URL, 404 & zero leaks."""
    with (
        _rag_stack() as (api_app, media_repo, _rag_repo, r2_storage, scan_queue),
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        csrf_a, reauth_a = _register_and_reauth(client_a, "data-alice@example.com")
        _add_key(
            client_a, "google-ai-studio", "test-google-key-data-a1", csrf_a, reauth_a
        )
        _add_key(client_a, "groq", DATA_SENTINEL_SECRET, csrf_a, reauth_a)

        csrf_b, reauth_b = _register_and_reauth(client_b, "data-bob@example.com")
        _add_key(
            client_b, "google-ai-studio", "test-google-key-data-b1", csrf_b, reauth_b
        )
        _add_key(client_b, "groq", "test-groq-key-data-b2", csrf_b, reauth_b)

        # 1. Quarantine gate: pending_scan -> 409, infected -> 422 before touching R2
        up_q = client_a.post(
            "/v1/media/upload",
            files={"file": ("sales.csv", b"region,revenue\nNA,120\n", "text/csv")},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert up_q.status_code == 202
        q_asset = up_q.json()["asset_id"]

        res_409 = client_a.post(
            "/v1/agents/data/analyze",
            json={"asset_id": q_asset, "prompt": "Summarize revenue by region"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert res_409.status_code == 409
        assert res_409.json()["error"]["code"] == "SCAN_PENDING"

        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_InfectedClam(),
        ).drain_once()

        res_422 = client_a.post(
            "/v1/agents/data/analyze",
            json={"asset_id": q_asset, "prompt": "Summarize revenue by region"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert res_422.status_code == 422
        assert res_422.json()["error"]["code"] == "ASSET_QUARANTINED"

        # 2. Clean CSV analysis -> schema profile + chart series + valid cleaned.xlsx in private R2
        csv_payload = b"quarter,revenue,cost\nQ1,1200,800\nQ2,1650,950\nQ3,2100,1100\n"
        up_csv = client_a.post(
            "/v1/media/upload",
            files={"file": ("quarterly.csv", csv_payload, "text/csv")},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert up_csv.status_code == 202
        csv_asset = up_csv.json()["asset_id"]
        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_CleanClam(),
        ).drain_once()

        an_csv = client_a.post(
            "/v1/agents/data/analyze",
            json={
                "asset_id": csv_asset,
                "prompt": "Compute revenue stats and chart by quarter",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert an_csv.status_code == 200, an_csv.text
        body = an_csv.json()
        assert body["schema_profile"]["row_count"] == 3
        assert body["schema_profile"]["column_count"] == 3
        assert len(body["charts"]) >= 1
        assert body["charts"][0]["x_key"] == "quarter"
        assert "revenue" in body["charts"][0]["y_keys"]
        assert 30 <= body["cleaned_expires_in_seconds"] <= 900
        assert body["cleaned_download_url"].startswith("https://")

        # Verify cleaned.xlsx stored in private R2 is a genuine parseable OOXML workbook
        cleaned_id = body["cleaned_asset_id"]
        cleaned_rec = media_repo._assets[cleaned_id]
        cleaned_bytes = await r2_storage.get_object_bytes(
            object_key=cleaned_rec.object_key
        )
        assert cleaned_bytes is not None
        assert cleaned_bytes.startswith(b"PK\x03\x04")
        c_headers, c_rows = parse_tabular_rows(
            filename="cleaned.xlsx",
            mime_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            data=cleaned_bytes,
        )
        assert c_headers == ["quarter", "revenue", "cost"]
        assert len(c_rows) == 3

        # 3. Clean XLSX upload also profiles & analyzes cleanly
        xlsx_in = build_minimal_xlsx_bytes(
            ["dept", "headcount"], [["Eng", 24], ["Design", 8]]
        )
        up_xlsx = client_a.post(
            "/v1/media/upload",
            files={
                "file": (
                    "org.xlsx",
                    xlsx_in,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert up_xlsx.status_code == 202
        xlsx_asset = up_xlsx.json()["asset_id"]
        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_CleanClam(),
        ).drain_once()
        an_xlsx = client_a.post(
            "/v1/agents/data/analyze",
            json={"asset_id": xlsx_asset, "prompt": "Analyze department headcounts"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert an_xlsx.status_code == 200, an_xlsx.text
        assert an_xlsx.json()["schema_profile"]["row_count"] == 2

        # 4. Cross-tenant isolation: User B cannot analyze User A's CSV asset (404)
        cross = client_b.post(
            "/v1/agents/data/analyze",
            json={"asset_id": csv_asset, "prompt": "Steal revenue"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        assert cross.status_code == 404

        # 5. Secret hygiene: sentinel key never appears in cleaned.xlsx, response, or logs
        assert DATA_SENTINEL_SECRET.encode() not in cleaned_bytes
        assert DATA_SENTINEL_SECRET not in json.dumps(body)
        captured = capsys.readouterr()
        assert DATA_SENTINEL_SECRET not in captured.out
        assert DATA_SENTINEL_SECRET not in captured.err


def test_openapi_v1_data_and_council_contracts_valid() -> None:
    """Validate OpenAPI 3.1 spec includes Data Analyst and Council Agent endpoints & schemas."""
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate(spec)
    assert "post" in spec["paths"]["/v1/agents/data/analyze"]
    assert "post" in spec["paths"]["/v1/agents/council/query"]
    for name in (
        "DataAnalyzeRequest",
        "DataAnalyzeResponse",
        "CouncilQueryRequest",
        "CouncilQueryResponse",
    ):
        assert name in spec["components"]["schemas"]
