"""OpenAPI contract tests and mock-server sync tests for Sprint 1 Part A routes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_MOCK_MAIN = REPO_ROOT / "mock-server" / "app" / "main.py"
_SPEC = importlib.util.spec_from_file_location("velqora_mock_auth_main", _MOCK_MAIN)
assert _SPEC is not None and _SPEC.loader is not None
_MOCK_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOCK_MOD)


def test_openapi_contains_all_sprint1_part_a_auth_and_key_routes() -> None:
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    paths = set(spec["paths"].keys())
    required = {
        "/v1/auth/signup",
        "/v1/auth/verify-email",
        "/v1/auth/login",
        "/v1/auth/logout",
        "/v1/auth/logout-all",
        "/v1/auth/password-reset/request",
        "/v1/auth/password-reset/confirm",
        "/v1/auth/totp/enroll",
        "/v1/auth/totp/verify",
        "/v1/auth/totp/disable",
        "/v1/auth/passkeys/register/options",
        "/v1/auth/passkeys/register/verify",
        "/v1/auth/passkeys/authenticate/options",
        "/v1/auth/passkeys/authenticate/verify",
        "/v1/auth/passkeys/{passkey_id}",
        "/v1/auth/sessions",
        "/v1/auth/sessions/{session_id}",
        "/v1/auth/reauth",
        "/v1/keys",
        "/v1/keys/{key_id}",
    }
    assert required.issubset(paths)
    assert (
        spec["components"]["securitySchemes"]["SessionCookie"]["name"]
        == "__Host-velqora_session"
    )
    assert (
        spec["components"]["securitySchemes"]["CsrfCookie"]["name"]
        == "__Host-velqora_csrf"
    )


def test_mock_server_auth_and_key_gateway_stubs() -> None:
    client = TestClient(_MOCK_MOD.app)
    r1 = client.post(
        "/v1/auth/signup",
        json={
            "email": "user@example.com",
            "password": "StrongPassword123!",
            "turnstile_token": "mock",
        },
    )
    assert r1.status_code == 202

    r2 = client.post(
        "/v1/auth/login",
        json={
            "email": "user@example.com",
            "password": "StrongPassword123!",
            "turnstile_token": "mock",
        },
    )
    assert r2.status_code == 200
    assert "csrf_token" in r2.json()

    r3 = client.post(
        "/v1/keys",
        json={
            "user_id": "00000000-0000-0000-0000-000000000001",
            "provider_id": "groq",
            "plaintext": "gsk_mock_1234",
        },
    )
    assert r3.status_code == 201
    assert r3.json()["masked_preview"] == "...mock"
