"""OpenAPI 3.1 contract and mock-server sync tests for Sprint 3 Part A chat routes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml
from fastapi.testclient import TestClient
from openapi_spec_validator import validate

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_MOCK_MAIN = REPO_ROOT / "mock-server" / "app" / "main.py"
_SPEC = importlib.util.spec_from_file_location("velqora_mock_chat_s3_main", _MOCK_MAIN)
assert _SPEC is not None and _SPEC.loader is not None
_MOCK_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOCK_MOD)


def test_openapi_contains_sprint3_part_a_chat_persistence_routes_and_schemas() -> None:
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate(spec)

    paths = set(spec["paths"].keys())
    required_paths = {
        "/v1/folders",
        "/v1/folders/{folder_id}",
        "/v1/threads",
        "/v1/threads/{thread_id}",
        "/v1/threads/{thread_id}/messages/{message_id}/branch",
        "/v1/chat/completions",
        "/v1/models",
    }
    assert required_paths.issubset(paths)

    schemas = set(spec["components"]["schemas"].keys())
    required_schemas = {
        "ChatFolder",
        "ChatThread",
        "ChatMessageRecord",
        "ChatThreadDetailResponse",
        "ChatMessageBranchRequest",
        "ProviderTermBadges",
        "IntentDelegationCard",
    }
    assert required_schemas.issubset(schemas)


def test_mock_server_chat_folder_thread_and_branch_stubs() -> None:
    client = TestClient(_MOCK_MOD.app)

    f_res = client.post("/v1/folders", json={"name": "Mock Folder", "sort_order": 1})
    assert f_res.status_code == 201
    fid = f_res.json()["folder_id"]

    t_res = client.post(
        "/v1/threads",
        json={"title": "Mock Thread", "agent_mode": "general", "folder_id": fid},
    )
    assert t_res.status_code == 201
    tid = t_res.json()["thread_id"]

    list_res = client.get("/v1/threads", params={"q": "Mock"})
    assert list_res.status_code == 200
    assert any(t["thread_id"] == tid for t in list_res.json()["threads"])

    detail_res = client.get(f"/v1/threads/{tid}")
    assert detail_res.status_code == 200
    assert detail_res.json()["thread"]["thread_id"] == tid

    patch_res = client.patch(f"/v1/threads/{tid}", json={"pinned": True})
    assert patch_res.status_code == 200
    assert patch_res.json()["pinned"] is True

    del_t = client.delete(f"/v1/threads/{tid}")
    assert del_t.status_code == 200
    assert del_t.json()["deleted"] is True

    del_f = client.delete(f"/v1/folders/{fid}")
    assert del_f.status_code == 200
    assert del_f.json()["deleted"] is True
