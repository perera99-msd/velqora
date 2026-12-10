"""Security tests for RFC 9116 /.well-known/security.txt, restore drill, and security docs."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import yaml
from conftest import export_ed25519_private_b64, generate_ed25519_pair
from fastapi.testclient import TestClient
from openapi_spec_validator import validate as validate_openapi

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.email import ConsoleEmailProvider
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.main import create_app
from scripts.verify_restore_drill import (
    build_default_offline_fixture,
    run_restore_drill,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_SECURITY_TXT = REPO_ROOT / "web" / "public" / ".well-known" / "security.txt"
RESTORE_DRILL_SCRIPT = REPO_ROOT / "scripts" / "verify_restore_drill.py"


def _make_api_client() -> TestClient:
    priv_key, _pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv_key)
    cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv="http://localhost:3000",
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    app = create_app(
        cfg=cfg,
        auth_repo=InMemoryAuthRepository(),
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(
            window_seconds=60,
            ip_max=100,
            account_max=50,
            lockout_threshold=999,
            lockout_base_seconds=1,
        ),
        email_provider=ConsoleEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test", private_key_b64=priv_b64
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    return TestClient(app)


def test_well_known_security_txt_rfc9116_and_web_parity() -> None:
    """Verify OpenAPI contract, API /.well-known/security.txt headers/fields, and Web parity."""
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate_openapi(spec)
    assert "/.well-known/security.txt" in spec["paths"]

    with _make_api_client() as client:
        resp = client.get("/.well-known/security.txt")
    assert resp.status_code == 200
    assert "text/plain" in resp.headers["content-type"]
    assert "charset=utf-8" in resp.headers["content-type"].lower()
    assert resp.headers.get("cache-control") == "public, max-age=3600"

    body = resp.text
    assert "Contact: mailto:security@velqora.dev" in body
    assert "Preferred-Languages: en" in body
    assert "Canonical: https://velqora.dev/.well-known/security.txt" in body
    assert (
        "Policy: https://github.com/perera99-msd/velqora/blob/main/docs/SECURITY.md"
        in body
    )
    assert ".invalid" not in body
    assert "localhost" not in body

    expires_lines = [line for line in body.splitlines() if line.startswith("Expires: ")]
    assert len(expires_lines) == 1
    expires_raw = expires_lines[0].removeprefix("Expires: ").strip()
    expires_dt = datetime.fromisoformat(expires_raw)
    assert expires_dt > datetime.now(UTC)

    assert WEB_SECURITY_TXT.exists()
    web_body = WEB_SECURITY_TXT.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert body.replace("\r\n", "\n") == web_body


def test_restore_drill_cli_and_fault_injection() -> None:
    """Verify scripts/verify_restore_drill.py passes offline and catches crypto/R2 faults."""
    proc = subprocess.run(
        [sys.executable, str(RESTORE_DRILL_SCRIPT), "--mode", "offline"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "test-google-0000-0000" not in proc.stdout
    assert "test-google-0000-0000" not in proc.stderr

    parsed = json.loads(proc.stdout)
    assert parsed["passed"] is True
    assert parsed["mode"] == "offline"
    assert parsed["rpo_target_minutes"] == 15
    assert parsed["rto_target_minutes"] == 120
    check_names = {c["name"]: c["passed"] for c in parsed["checks"]}
    assert check_names == {
        "schema_and_rls": True,
        "tenant_counts_and_isolation": True,
        "vault_crypto_integrity": True,
        "r2_manifest_integrity": True,
    }

    # Fault 1: Corrupted ciphertext MUST fail vault_crypto_integrity
    base = build_default_offline_fixture()
    row0 = base.vault_rows[0]
    corrupted_ct = bytes([row0.ciphertext[0] ^ 0xFF]) + row0.ciphertext[1:]
    bad_ct_fixture = replace(base, vault_rows=[replace(row0, ciphertext=corrupted_ct)])
    bad_ct_report = run_restore_drill(bad_ct_fixture)
    assert bad_ct_report.passed is False
    assert {c.name: c.passed for c in bad_ct_report.checks}[
        "vault_crypto_integrity"
    ] is False

    # Fault 2: Swapped user_id AAD MUST fail vault_crypto_integrity
    bad_aad_fixture = replace(
        base,
        vault_rows=[replace(row0, user_id="33333333-3333-4333-8333-333333333333")],
    )
    bad_aad_report = run_restore_drill(bad_aad_fixture)
    assert bad_aad_report.passed is False
    assert {c.name: c.passed for c in bad_aad_report.checks}[
        "vault_crypto_integrity"
    ] is False

    # Fault 3: Missing R2 object MUST fail r2_manifest_integrity
    missing_r2_fixture = replace(base, r2_objects={})
    missing_r2_report = run_restore_drill(missing_r2_fixture)
    assert missing_r2_report.passed is False
    assert {c.name: c.passed for c in missing_r2_report.checks}[
        "r2_manifest_integrity"
    ] is False

    # Fault 4: Corrupted R2 object bytes MUST fail r2_manifest_integrity
    clean_key = base.media_rows[0].object_key
    bad_r2_fixture = replace(base, r2_objects={clean_key: b"tampered-bytes"})
    bad_r2_report = run_restore_drill(bad_r2_fixture)
    assert bad_r2_report.passed is False
    assert {c.name: c.passed for c in bad_r2_report.checks}[
        "r2_manifest_integrity"
    ] is False


def test_security_policy_runbook_and_launch_readiness_docs() -> None:
    """Verify required operational security docs exist with actionable runbook & checklist controls."""
    sec_doc = (REPO_ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8")
    runbook_doc = (REPO_ROOT / "docs" / "SECURITY_BREACH_RUNBOOK.md").read_text(
        encoding="utf-8"
    )
    launch_doc = (REPO_ROOT / "docs" / "LAUNCH_READINESS.md").read_text(
        encoding="utf-8"
    )

    # docs/SECURITY.md required disclosures
    assert "Safe Harbor" in sec_doc
    assert "security@velqora.dev" in sec_doc
    assert "Third-Party Upstream AI Providers" in sec_doc
    assert "Track 1" in sec_doc

    # docs/SECURITY_BREACH_RUNBOOK.md actionable mappings
    assert "POST /v1/admin/kill-switch" in runbook_doc
    assert "POST /v1/admin/users/{user_id}/suspend" in runbook_doc
    assert "POST /v1/account/delete" in runbook_doc
    assert "72-Hour" in runbook_doc
    assert "Rotate Your Connected AI Provider API Keys" in runbook_doc
    assert "verify_restore_drill.py" in runbook_doc

    # docs/LAUNCH_READINESS.md Phase 1 & Phase 2 launch checklists
    assert "Phase 1" in launch_doc
    assert "Phase 2" in launch_doc
    assert "FORCE ROW LEVEL SECURITY" in launch_doc
    assert "/.well-known/security.txt" in launch_doc
    assert "verify_restore_drill.py" in launch_doc
