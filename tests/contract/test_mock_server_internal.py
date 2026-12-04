"""Contract test ensuring mock-server internal Key Broker endpoints stay in sync with OpenAPI."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

_MOCK_MAIN = (
    Path(__file__).resolve().parent.parent.parent / "mock-server" / "app" / "main.py"
)
_SPEC = importlib.util.spec_from_file_location("velqora_mock_main", _MOCK_MAIN)
assert _SPEC is not None and _SPEC.loader is not None
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)


def test_mock_server_internal_key_broker_contract() -> None:
    client = TestClient(_MODULE.app)
    headers = {"Authorization": "Bearer mock-service-token"}
    user_id = str(uuid.uuid4())

    store = client.post(
        "/internal/v1/keys/store",
        json={
            "user_id": user_id,
            "provider_id": "groq",
            "plaintext": "gsk_mock_contract_1234",
        },
        headers=headers,
    )
    assert store.status_code == 201
    key_id = store.json()["key_id"]
    assert store.json()["masked_preview"] == "...1234"

    unwrap_ok = client.post(
        "/internal/v1/keys/unwrap-for-call",
        json={"user_id": user_id, "key_id": key_id, "provider_id": "groq"},
        headers=headers,
    )
    assert unwrap_ok.status_code == 200
    assert unwrap_ok.json()["plaintext"] == "gsk_mock_contract_1234"

    unwrap_mismatch = client.post(
        "/internal/v1/keys/unwrap-for-call",
        json={"user_id": user_id, "key_id": key_id, "provider_id": "openai"},
        headers=headers,
    )
    assert unwrap_mismatch.status_code == 403

    shred = client.post(f"/internal/v1/users/{user_id}/shred", headers=headers)
    assert shred.status_code == 200
    assert shred.json()["shredded"] is True
