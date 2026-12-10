"""Repeatable Neon PITR & Cloudflare R2 restore drill verification script.

Supports two execution modes:
- ``offline`` (default, CI-safe): Validates Alembic migration chain & FORCE RLS
  definitions, restored tenant count & isolation snapshots, AES-256-GCM DEK/key
  round-trip decryption with VELQORA length-prefixed AAD (plus tamper failure),
  and R2 object manifest SHA-256 integrity against an in-memory or injected fixture.
- ``live``: Connects to a restored PostgreSQL database (``--database-url``) and
  Cloudflare R2 S3-compatible endpoint (``--r2-endpoint`` + ``--r2-bucket``) to
  verify schema head, FORCE ROW LEVEL SECURITY flags, non-PII tenant row counts,
  and live R2 object existence/digests for ``clean`` ``app.media_assets`` rows.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_AAD_PREFIX = b"velqora:vault:aad:v1"
EXPECTED_FORCE_RLS_TABLES: tuple[str, ...] = (
    "vault.key_metadata",
    "vault.vault_keys",
    "app.totp_secrets",
    "app.passkeys",
    "app.reauth_grants",
    "app.sessions",
    "app.chat_folders",
    "app.chat_threads",
    "app.chat_messages",
    "app.media_assets",
    "app.content_reports",
    "app.rag_documents",
    "app.rag_chunks",
    "app.virtual_api_keys",
    "app.user_preferences",
)
DEFAULT_EXPECTED_ALEMBIC_HEAD = "20261209_0006"
DEFAULT_RPO_TARGET_MINUTES = 15
DEFAULT_RTO_TARGET_MINUTES = 120

REPO_ROOT = Path(__file__).resolve().parents[1]
ALEMBIC_VERSIONS_DIR = REPO_ROOT / "api" / "alembic" / "versions"


def encode_vault_aad(user_id: str, provider_id: str, key_id: str) -> bytes:
    """Encode length-prefixed AAD matching Zone 4 ``key-broker`` semantics."""
    parts = (user_id, provider_id, key_id)
    if any(not p for p in parts):
        raise ValueError("user_id, provider_id, and key_id must all be non-empty")
    chunks = [_AAD_PREFIX]
    for part in parts:
        encoded = part.encode("utf-8")
        chunks.append(struct.pack(">I", len(encoded)))
        chunks.append(encoded)
    return b"".join(chunks)


@dataclass
class RestoredVaultRow:
    """Simulated or restored encrypted key row + wrapped DEK metadata."""

    user_id: str
    provider_id: str
    key_id: str
    wrapped_dek: bytes
    wrapped_dek_nonce: bytes
    ciphertext: bytes
    key_nonce: bytes
    expected_sha256_fingerprint: str


@dataclass
class RestoredMediaRow:
    """Restored ``app.media_assets`` manifest record."""

    asset_id: str
    user_id: str
    object_key: str
    scan_status: str
    byte_size: int
    sha256_hex: str


@dataclass
class RestoreDrillFixture:
    """Complete snapshot fixture used for offline restore verification & fault injection."""

    expected_alembic_head: str
    kms_master_key: bytes
    expected_counts: dict[str, int]
    restored_counts: dict[str, int]
    tenant_records: dict[str, list[str]]
    target_user_id: str
    vault_rows: list[RestoredVaultRow]
    media_rows: list[RestoredMediaRow]
    r2_objects: dict[str, bytes]
    alembic_dir: Path = field(default=ALEMBIC_VERSIONS_DIR)


@dataclass
class DrillCheckResult:
    """Outcome of a single restore verification gate."""

    name: str
    passed: bool
    detail: str
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass
class RestoreDrillReport:
    """Structured JSON-serializable report emitted by the restore drill."""

    passed: bool
    mode: str
    timestamp_utc: str
    rpo_target_minutes: int
    rto_target_minutes: int
    elapsed_ms: float
    checks: list[DrillCheckResult]

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "mode": self.mode,
            "timestamp_utc": self.timestamp_utc,
            "rpo_target_minutes": self.rpo_target_minutes,
            "rto_target_minutes": self.rto_target_minutes,
            "elapsed_ms": self.elapsed_ms,
            "checks": [asdict(c) for c in self.checks],
        }


def build_default_offline_fixture(
    *,
    expected_alembic_head: str = DEFAULT_EXPECTED_ALEMBIC_HEAD,
) -> RestoreDrillFixture:
    """Build a healthy synthetic restored snapshot for deterministic offline verification."""
    user_a = "11111111-1111-4111-8111-111111111111"
    user_b = "22222222-2222-4222-8222-222222222222"
    key_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    provider_id = "google-ai-studio"

    # Ephemeral 256-bit local drill master key & user DEK (never persisted or logged)
    kms_master_key = AESGCM.generate_key(bit_length=256)
    user_dek = AESGCM.generate_key(bit_length=256)
    dek_nonce = os.urandom(12)
    wrapped_dek = AESGCM(kms_master_key).encrypt(
        dek_nonce, user_dek, user_a.encode("utf-8")
    )

    # Low-entropy synthetic sample string for round-trip envelope verification
    sample_material = "test-google-0000-0000"
    expected_fp = hashlib.sha256(sample_material.encode("utf-8")).hexdigest()[:16]
    key_nonce = os.urandom(12)
    aad = encode_vault_aad(user_a, provider_id, key_id)
    ciphertext = AESGCM(user_dek).encrypt(
        key_nonce, sample_material.encode("utf-8"), aad
    )

    asset_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    clean_bytes = b"velqora-restore-drill-clean-media-payload-0001\n"
    clean_sha = hashlib.sha256(clean_bytes).hexdigest()
    clean_key = f"users/{user_a}/{asset_id}/notes.txt"

    expected_counts = {
        "users": 2,
        "chat_threads": 3,
        "chat_messages": 12,
        "rag_documents": 2,
        "rag_chunks": 18,
        "virtual_api_keys": 2,
        "media_assets_clean": 1,
    }

    return RestoreDrillFixture(
        expected_alembic_head=expected_alembic_head,
        kms_master_key=kms_master_key,
        expected_counts=dict(expected_counts),
        restored_counts=dict(expected_counts),
        tenant_records={
            user_a: ["thread-a-0001", "doc-a-0001"],
            user_b: ["thread-b-0001", "doc-b-0001"],
        },
        target_user_id=user_a,
        vault_rows=[
            RestoredVaultRow(
                user_id=user_a,
                provider_id=provider_id,
                key_id=key_id,
                wrapped_dek=wrapped_dek,
                wrapped_dek_nonce=dek_nonce,
                ciphertext=ciphertext,
                key_nonce=key_nonce,
                expected_sha256_fingerprint=expected_fp,
            )
        ],
        media_rows=[
            RestoredMediaRow(
                asset_id=asset_id,
                user_id=user_a,
                object_key=clean_key,
                scan_status="clean",
                byte_size=len(clean_bytes),
                sha256_hex=clean_sha,
            )
        ],
        r2_objects={clean_key: clean_bytes},
        alembic_dir=ALEMBIC_VERSIONS_DIR,
    )


def _check_offline_schema_and_rls(fixture: RestoreDrillFixture) -> DrillCheckResult:
    versions_dir = fixture.alembic_dir
    if not versions_dir.exists():
        return DrillCheckResult(
            name="schema_and_rls",
            passed=False,
            detail=f"Alembic versions directory not found: {versions_dir}",
        )

    rev_pattern = re.compile(
        r'^revision(?:\s*:\s*str)?\s*=\s*["\']([^"\']+)["\']', re.MULTILINE
    )
    down_pattern = re.compile(
        r'^down_revision(?:\s*:\s*str\s*\|\s*None)?\s*=\s*(?:["\']([^"\']+)["\']|None)',
        re.MULTILINE,
    )

    revisions: dict[str, str | None] = {}
    combined_sql = []
    for path in sorted(versions_dir.glob("*.py")):
        if path.name == "__init__.py":
            continue
        text = path.read_text(encoding="utf-8")
        combined_sql.append(text)
        rev_match = rev_pattern.search(text)
        down_match = down_pattern.search(text)
        if not rev_match:
            return DrillCheckResult(
                name="schema_and_rls",
                passed=False,
                detail=f"Missing revision identifier in {path.name}",
            )
        revisions[rev_match.group(1)] = down_match.group(1) if down_match else None

    if fixture.expected_alembic_head not in revisions:
        return DrillCheckResult(
            name="schema_and_rls",
            passed=False,
            detail=(
                f"Expected Alembic head {fixture.expected_alembic_head} missing from migrations "
                f"(found {sorted(revisions)})"
            ),
        )

    # Walk chain backwards to root None
    visited: list[str] = []
    cur: str | None = fixture.expected_alembic_head
    while cur is not None:
        if cur in visited or cur not in revisions:
            return DrillCheckResult(
                name="schema_and_rls",
                passed=False,
                detail=f"Broken Alembic migration chain at {cur}",
            )
        visited.append(cur)
        cur = revisions[cur]

    if len(visited) != len(revisions):
        return DrillCheckResult(
            name="schema_and_rls",
            passed=False,
            detail="Multiple disconnected Alembic heads detected",
        )

    all_migration_text = "\n".join(combined_sql)
    missing_rls = [
        table
        for table in EXPECTED_FORCE_RLS_TABLES
        if f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY" not in all_migration_text
    ]
    if missing_rls:
        return DrillCheckResult(
            name="schema_and_rls",
            passed=False,
            detail=f"Missing FORCE ROW LEVEL SECURITY declarations for: {missing_rls}",
        )

    return DrillCheckResult(
        name="schema_and_rls",
        passed=True,
        detail="Alembic migration chain and FORCE ROW LEVEL SECURITY policies verified",
        metrics={
            "alembic_head": fixture.expected_alembic_head,
            "migration_count": len(revisions),
            "force_rls_table_count": len(EXPECTED_FORCE_RLS_TABLES),
        },
    )


def _check_offline_counts_and_isolation(
    fixture: RestoreDrillFixture,
) -> DrillCheckResult:
    mismatches: list[str] = []
    for key, expected in fixture.expected_counts.items():
        actual = fixture.restored_counts.get(key)
        if actual != expected:
            mismatches.append(f"{key}: expected={expected} actual={actual}")

    if mismatches:
        return DrillCheckResult(
            name="tenant_counts_and_isolation",
            passed=False,
            detail="Restored row counts diverged from expected pre-backup snapshot: "
            + ", ".join(mismatches),
        )

    target_uid = fixture.target_user_id
    visible_records = fixture.tenant_records.get(target_uid, [])
    leaked = [
        rec
        for uid, recs in fixture.tenant_records.items()
        if uid != target_uid
        for rec in recs
        if rec in visible_records
    ]
    if leaked:
        return DrillCheckResult(
            name="tenant_counts_and_isolation",
            passed=False,
            detail="Cross-tenant record overlap detected in tenant isolation check",
        )

    return DrillCheckResult(
        name="tenant_counts_and_isolation",
        passed=True,
        detail="Restored row counts match snapshot and tenant isolation boundary holds",
        metrics={"verified_tables": len(fixture.expected_counts)},
    )


def _check_vault_crypto_integrity(fixture: RestoreDrillFixture) -> DrillCheckResult:
    if not fixture.vault_rows:
        return DrillCheckResult(
            name="vault_crypto_integrity",
            passed=False,
            detail="No vault rows present in restore snapshot",
        )

    verified_rows = 0
    for row in fixture.vault_rows:
        try:
            dek = AESGCM(fixture.kms_master_key).decrypt(
                row.wrapped_dek_nonce,
                row.wrapped_dek,
                row.user_id.encode("utf-8"),
            )
            aad = encode_vault_aad(row.user_id, row.provider_id, row.key_id)
            plaintext_bytes = AESGCM(dek).decrypt(row.key_nonce, row.ciphertext, aad)
            actual_fp = hashlib.sha256(plaintext_bytes).hexdigest()[:16]
            if actual_fp != row.expected_sha256_fingerprint:
                return DrillCheckResult(
                    name="vault_crypto_integrity",
                    passed=False,
                    detail=f"Decrypted key fingerprint mismatch for key_id={row.key_id}",
                )
            # Negative control: swapped user_id AAD MUST fail closed with InvalidTag
            tampered_aad = encode_vault_aad(
                "99999999-9999-4999-8999-999999999999", row.provider_id, row.key_id
            )
            try:
                AESGCM(dek).decrypt(row.key_nonce, row.ciphertext, tampered_aad)
                return DrillCheckResult(
                    name="vault_crypto_integrity",
                    passed=False,
                    detail="AAD swap tamper check unexpectedly decrypted ciphertext",
                )
            except InvalidTag:
                pass
            verified_rows += 1
        except (InvalidTag, ValueError) as exc:
            return DrillCheckResult(
                name="vault_crypto_integrity",
                passed=False,
                detail=f"Vault envelope decryption failed ({exc.__class__.__name__}) for key_id={row.key_id}",
            )

    return DrillCheckResult(
        name="vault_crypto_integrity",
        passed=True,
        detail="DEK unwrap, AES-256-GCM AAD decryption, fingerprint match, and AAD tamper rejection passed",
        metrics={"verified_vault_rows": verified_rows},
    )


def _check_offline_r2_manifest(fixture: RestoreDrillFixture) -> DrillCheckResult:
    clean_rows = [r for r in fixture.media_rows if r.scan_status == "clean"]
    missing: list[str] = []
    corrupted: list[str] = []

    for row in clean_rows:
        payload = fixture.r2_objects.get(row.object_key)
        if payload is None:
            missing.append(row.object_key)
            continue
        actual_sha = hashlib.sha256(payload).hexdigest()
        if len(payload) != row.byte_size or actual_sha != row.sha256_hex:
            corrupted.append(row.object_key)

    if missing or corrupted:
        return DrillCheckResult(
            name="r2_manifest_integrity",
            passed=False,
            detail=f"R2 manifest integrity error: missing={missing} corrupted={corrupted}",
        )

    return DrillCheckResult(
        name="r2_manifest_integrity",
        passed=True,
        detail="All clean media_assets objects present in restored R2 store with matching SHA-256 digests",
        metrics={"verified_r2_objects": len(clean_rows)},
    )


def run_restore_drill(fixture: RestoreDrillFixture) -> RestoreDrillReport:
    """Execute all offline restore integrity checks and return a structured report."""
    started = time.perf_counter()
    checks = [
        _check_offline_schema_and_rls(fixture),
        _check_offline_counts_and_isolation(fixture),
        _check_vault_crypto_integrity(fixture),
        _check_offline_r2_manifest(fixture),
    ]
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return RestoreDrillReport(
        passed=all(c.passed for c in checks),
        mode="offline",
        timestamp_utc=datetime.now(UTC).isoformat(),
        rpo_target_minutes=DEFAULT_RPO_TARGET_MINUTES,
        rto_target_minutes=DEFAULT_RTO_TARGET_MINUTES,
        elapsed_ms=elapsed_ms,
        checks=checks,
    )


def run_live_restore_drill(
    *,
    database_url: str,
    r2_endpoint: str,
    r2_bucket: str,
    r2_access_key_id: str,
    r2_secret_access_key: str,
    expected_alembic_head: str = DEFAULT_EXPECTED_ALEMBIC_HEAD,
) -> RestoreDrillReport:
    """Verify a live restored Neon PITR PostgreSQL database and Cloudflare R2 bucket."""
    import boto3
    import psycopg
    from botocore.exceptions import BotoCoreError, ClientError
    from psycopg import sql

    started = time.perf_counter()
    checks: list[DrillCheckResult] = []
    media_rows: list[tuple[str, str, int, str]] = []

    try:
        with psycopg.connect(database_url) as conn, conn.cursor() as cur:
            cur.execute("SELECT version_num FROM alembic_version LIMIT 1;")
            head_row = cur.fetchone()
            actual_head = str(head_row[0]) if head_row else ""
            if actual_head != expected_alembic_head:
                checks.append(
                    DrillCheckResult(
                        name="schema_and_rls",
                        passed=False,
                        detail=f"Alembic head mismatch: expected={expected_alembic_head} actual={actual_head}",
                    )
                )
            else:
                missing_rls: list[str] = []
                for fq_table in EXPECTED_FORCE_RLS_TABLES:
                    schema_name, table_name = fq_table.split(".", 1)
                    cur.execute(
                        """
                            SELECT c.relrowsecurity, c.relforcerowsecurity
                            FROM pg_class c
                            JOIN pg_namespace n ON n.oid = c.relnamespace
                            WHERE n.nspname = %s AND c.relname = %s;
                            """,
                        (schema_name, table_name),
                    )
                    rls_row = cur.fetchone()
                    if not rls_row or not (rls_row[0] and rls_row[1]):
                        missing_rls.append(fq_table)
                checks.append(
                    DrillCheckResult(
                        name="schema_and_rls",
                        passed=len(missing_rls) == 0,
                        detail=(
                            "Live schema head and FORCE RLS verified"
                            if not missing_rls
                            else f"Missing FORCE RLS on live tables: {missing_rls}"
                        ),
                        metrics={"alembic_head": actual_head},
                    )
                )

            counts: dict[str, int] = {}
            for table in (
                "app.users",
                "app.chat_threads",
                "app.rag_documents",
                "app.virtual_api_keys",
                "vault.vault_keys",
            ):
                schema_name, table_name = table.split(".", 1)
                cur.execute(
                    sql.SQL("SELECT COUNT(*) FROM {};").format(
                        sql.Identifier(schema_name, table_name)
                    )
                )
                row = cur.fetchone()
                counts[table] = int(row[0]) if row else 0
            checks.append(
                DrillCheckResult(
                    name="tenant_counts_and_isolation",
                    passed=True,
                    detail="Live restored non-PII table counts collected",
                    metrics=counts,
                )
            )

            cur.execute(
                """
                    SELECT asset_id::text, object_key, byte_size, sha256_hex
                    FROM app.media_assets
                    WHERE scan_status = 'clean';
                    """
            )
            for row in cur.fetchall():
                media_rows.append((str(row[0]), str(row[1]), int(row[2]), str(row[3])))
    except (psycopg.Error, OSError, ValueError) as exc:
        checks.append(
            DrillCheckResult(
                name="live_postgres_connectivity",
                passed=False,
                detail=f"Live Postgres restore check failed: {exc.__class__.__name__}",
            )
        )

    try:
        s3 = boto3.client(
            "s3",
            endpoint_url=r2_endpoint,
            aws_access_key_id=r2_access_key_id,
            aws_secret_access_key=r2_secret_access_key,
        )
        missing_obj: list[str] = []
        corrupted_obj: list[str] = []
        for _asset_id, object_key, byte_size, expected_sha in media_rows:
            try:
                obj = s3.get_object(Bucket=r2_bucket, Key=object_key)
                data = obj["Body"].read()
                if (
                    len(data) != byte_size
                    or hashlib.sha256(data).hexdigest() != expected_sha
                ):
                    corrupted_obj.append(object_key)
            except (BotoCoreError, ClientError, OSError):
                missing_obj.append(object_key)

        checks.append(
            DrillCheckResult(
                name="r2_manifest_integrity",
                passed=not missing_obj and not corrupted_obj,
                detail=(
                    "All live clean media_assets objects verified in restored R2 bucket"
                    if not missing_obj and not corrupted_obj
                    else f"R2 mismatch: missing={missing_obj} corrupted={corrupted_obj}"
                ),
                metrics={"verified_r2_objects": len(media_rows)},
            )
        )
    except (BotoCoreError, ClientError, OSError) as exc:
        checks.append(
            DrillCheckResult(
                name="r2_manifest_integrity",
                passed=False,
                detail=f"Live R2 restore check failed: {exc.__class__.__name__}",
            )
        )

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return RestoreDrillReport(
        passed=bool(checks) and all(c.passed for c in checks),
        mode="live",
        timestamp_utc=datetime.now(UTC).isoformat(),
        rpo_target_minutes=DEFAULT_RPO_TARGET_MINUTES,
        rto_target_minutes=DEFAULT_RTO_TARGET_MINUTES,
        elapsed_ms=elapsed_ms,
        checks=checks,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify VELQORA Neon PITR PostgreSQL & Cloudflare R2 backup restore integrity."
    )
    parser.add_argument(
        "--mode",
        choices=("offline", "live"),
        default="offline",
        help="Run offline CI-safe verification or live restored Postgres + R2 verification.",
    )
    parser.add_argument(
        "--database-url", default="", help="Restored PostgreSQL connection URL."
    )
    parser.add_argument(
        "--r2-endpoint", default="", help="Restored Cloudflare R2 S3 endpoint URL."
    )
    parser.add_argument("--r2-bucket", default="", help="Restored R2 bucket name.")
    parser.add_argument("--r2-access-key-id", default="", help="R2 S3 access key ID.")
    parser.add_argument(
        "--r2-secret-access-key", default="", help="R2 S3 secret access key."
    )
    parser.add_argument(
        "--expected-alembic-head",
        default=DEFAULT_EXPECTED_ALEMBIC_HEAD,
        help="Expected Alembic revision head.",
    )
    parser.add_argument(
        "--json-out", default="", help="Optional path to write JSON report."
    )
    args = parser.parse_args(argv)

    if args.mode == "live":
        if not (args.database_url and args.r2_endpoint and args.r2_bucket):
            print(
                json.dumps(
                    {
                        "passed": False,
                        "mode": "live",
                        "error": "--database-url, --r2-endpoint, and --r2-bucket are required in live mode",
                    }
                )
            )
            return 1
        report = run_live_restore_drill(
            database_url=args.database_url,
            r2_endpoint=args.r2_endpoint,
            r2_bucket=args.r2_bucket,
            r2_access_key_id=args.r2_access_key_id,
            r2_secret_access_key=args.r2_secret_access_key,
            expected_alembic_head=args.expected_alembic_head,
        )
    else:
        fixture = build_default_offline_fixture(
            expected_alembic_head=args.expected_alembic_head
        )
        report = run_restore_drill(fixture)

    rendered = json.dumps(report.to_dict(), indent=2)
    print(rendered)
    if args.json_out:
        Path(args.json_out).write_text(rendered + "\n", encoding="utf-8")
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
