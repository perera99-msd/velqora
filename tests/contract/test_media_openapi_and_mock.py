"""OpenAPI 3.1 contract and mock-server sync tests for Sprint 4 Part A media routes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from openapi_spec_validator import validate

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_MOCK_MAIN = REPO_ROOT / "mock-server" / "app" / "main.py"
_SPEC = importlib.util.spec_from_file_location("velqora_mock_media_s4_main", _MOCK_MAIN)
assert _SPEC is not None and _SPEC.loader is not None
_MOCK_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOCK_MOD)


def test_openapi_contains_sprint4_part_a_media_routes_and_schemas() -> None:
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate(spec)

    paths = set(spec["paths"].keys())
    required_paths = {
        "/v1/media/upload",
        "/v1/media/{asset_id}",
        "/v1/media/{asset_id}/download-url",
        "/v1/media/{asset_id}/report",
    }
    assert required_paths.issubset(paths)

    schemas = set(spec["components"]["schemas"].keys())
    required_schemas = {
        "MediaAssetSummary",
        "MediaSignedUrlResponse",
        "ContentReportCreateRequest",
        "ContentReportResponse",
    }
    assert required_schemas.issubset(schemas)


def test_mock_server_media_upload_download_report_and_delete_stubs() -> None:
    client = TestClient(_MOCK_MOD.app)

    up = client.post("/v1/media/upload")
    assert up.status_code == 202
    aid = up.json()["asset_id"]

    meta = client.get(f"/v1/media/{aid}")
    assert meta.status_code == 200
    assert meta.json()["asset_id"] == aid

    dl = client.get(f"/v1/media/{aid}/download-url", params={"expires_in": 300})
    assert dl.status_code == 200
    assert dl.json()["expires_in_seconds"] == 300

    rep = client.post(
        f"/v1/media/{aid}/report",
        json={"reason": "unsafe_content", "takedown_immediately": True},
    )
    assert rep.status_code == 201
    assert rep.json()["taken_down"] is True

    assert client.get(f"/v1/media/{aid}/download-url").status_code == 410
