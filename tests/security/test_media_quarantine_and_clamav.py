"""End-to-end API & worker tests for R2 quarantine, magic-byte validation, ClamAV & takedown."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.db.media_repository import InMemoryMediaRepository
from api.app.main import create_app as create_api_app
from api.app.storage.r2_client import InMemoryR2StorageClient, purge_expired_assets
from api.app.workers.clamav_scanner import (
    EICAR_TEST_SIGNATURE,
    ClamAVScannerWorker,
    InMemoryScanQueue,
    MockClamAVClient,
)
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider
from tests.security.test_chat_failover_and_gate import _signup_login_and_reauth

R2_TEST_SECRET = "test-r2-secret-value-never-leak-9999"

VALID_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VALID_MP3 = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 32
VALID_PDF = b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
VALID_CSV = b"col_a,col_b\n1,2\n3,4\n"


def _headers(csrf: str) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf}


@contextmanager
def _media_stack() -> Iterator[
    tuple[
        TestClient,
        InMemoryMediaRepository,
        InMemoryR2StorageClient,
        InMemoryScanQueue,
        ClamAVScannerWorker,
    ]
]:
    media_repo = InMemoryMediaRepository()
    storage = InMemoryR2StorageClient(bucket_name="velqora-private-test")
    queue = InMemoryScanQueue()
    worker = ClamAVScannerWorker(
        repo=media_repo,
        storage=storage,
        queue=queue,
        clamav=MockClamAVClient(),
    )
    cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        r2_mode="memory",
        r2_bucket_name="velqora-private-test",
        r2_secret_access_key=R2_TEST_SECRET,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    app = create_api_app(
        cfg=cfg,
        auth_repo=InMemoryAuthRepository(),
        media_repo=media_repo,
        r2_storage=storage,
        scan_queue=queue,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    with TestClient(app, base_url="https://testserver") as client:
        yield client, media_repo, storage, queue, worker


def test_valid_uploads_quarantine_clamav_promotion_and_signed_urls(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Valid PNG/MP3/CSV/PDF land in quarantine, pass ClamAV, promote, and issue <= 900s URL."""
    with _media_stack() as (client, media_repo, storage, queue, worker):
        csrf, _ = _signup_login_and_reauth(client, "media-ok@example.com")

        samples = [
            ("diagram.png", "image/png", VALID_PNG),
            ("clip.mp3", "audio/mpeg", VALID_MP3),
            ("report.pdf", "application/pdf", VALID_PDF),
            ("sales.csv", "text/csv", VALID_CSV),
        ]

        for fname, mime, payload in samples:
            up = client.post(
                "/v1/media/upload",
                files={"file": (fname, payload, mime)},
                headers=_headers(csrf),
            )
            assert up.status_code == 202
            body = up.json()
            aid = body["asset_id"]
            assert body["scan_status"] == "pending_scan"
            assert body["mime_type"] == mime
            assert "object_key" not in body

            # While pending_scan, download-url MUST return 409 Conflict
            pending_dl = client.get(f"/v1/media/{aid}/download-url")
            assert pending_dl.status_code == 409

            # Verify object exists in quarantine prefix before scan
            stored = asyncio.run(
                media_repo.get_asset(
                    user_id=next(iter(media_repo._assets.values())).user_id,
                    asset_id=aid,
                )
            )
            assert stored is not None
            assert stored.object_key.startswith("quarantine/")
            quarantine_key = stored.object_key
            assert storage.object_exists(quarantine_key)

            # Run async ClamAV worker -> promotes to users/{user_id}/{asset_id}/...
            assert len(queue) == 1
            scanned = asyncio.run(worker.drain_all())
            assert len(scanned) == 1
            assert scanned[0].scan_status == "clean"
            assert scanned[0].object_key.startswith("users/")
            assert not storage.object_exists(quarantine_key)
            assert storage.object_exists(scanned[0].object_key)

            # Clean asset issues short-lived signed URL (<= 900s)
            dl = client.get(
                f"/v1/media/{aid}/download-url",
                params={"expires_in": 600},
            )
            assert dl.status_code == 200
            dl_body = dl.json()
            assert dl_body["expires_in_seconds"] == 600
            assert "X-Amz-Expires=600" in dl_body["download_url"]
            assert R2_TEST_SECRET not in dl_body["download_url"]

        captured = capsys.readouterr()
        assert R2_TEST_SECRET not in captured.out
        assert R2_TEST_SECRET not in captured.err


def test_eicar_malware_deleted_from_quarantine_and_blocked(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """EICAR payload is flagged infected, deleted immediately from R2, and blocked from download."""
    with _media_stack() as (client, media_repo, storage, _queue, worker):
        csrf, _ = _signup_login_and_reauth(client, "eicar@example.com")

        up = client.post(
            "/v1/media/upload",
            files={"file": ("eicar.txt", EICAR_TEST_SIGNATURE, "text/plain")},
            headers=_headers(csrf),
        )
        assert up.status_code == 202
        aid = up.json()["asset_id"]
        asset_before = media_repo._assets[aid]
        q_key = asset_before.object_key
        assert storage.object_exists(q_key)

        _ = capsys.readouterr()
        results = asyncio.run(worker.drain_all())
        captured = capsys.readouterr()

        assert len(results) == 1
        assert results[0].scan_status == "infected"
        # Quarantine object MUST be deleted immediately
        assert not storage.object_exists(q_key)
        assert "malware_detected_deleted" in captured.err
        # File contents must NEVER be logged
        assert EICAR_TEST_SIGNATURE.decode("ascii") not in captured.err
        assert EICAR_TEST_SIGNATURE.decode("ascii") not in captured.out

        # Status reflects infected and download-url is blocked with 422
        meta = client.get(f"/v1/media/{aid}")
        assert meta.status_code == 200
        assert meta.json()["scan_status"] == "infected"
        dl = client.get(f"/v1/media/{aid}/download-url")
        assert dl.status_code == 422


def test_spoofed_executables_svg_mime_mismatch_and_oversized_rejected_pre_r2() -> None:
    """Disguised executables, SVG scripts, and oversized uploads fail before touching R2."""
    with _media_stack() as (client, _media_repo, storage, queue, _worker):
        csrf, _ = _signup_login_and_reauth(client, "validator@example.com")

        # 1. Windows PE executable disguised as .png
        exe_res = client.post(
            "/v1/media/upload",
            files={"file": ("avatar.png", b"MZ\x90\x00\x03\x00\x00\x00", "image/png")},
            headers=_headers(csrf),
        )
        assert exe_res.status_code == 422
        assert exe_res.json()["error"]["code"] == "DISALLOWED_EXECUTABLE"

        # 2. SVG script payload disguised as .png
        svg_res = client.post(
            "/v1/media/upload",
            files={
                "file": (
                    "xss.png",
                    b"<svg onload=alert(1)></svg>",
                    "image/png",
                )
            },
            headers=_headers(csrf),
        )
        assert svg_res.status_code == 422
        assert svg_res.json()["error"]["code"] == "DISALLOWED_ACTIVE_CONTENT"

        # 3. Valid PDF bytes with mismatched declared MIME
        mime_res = client.post(
            "/v1/media/upload",
            files={"file": ("doc.pdf", VALID_PDF, "image/png")},
            headers=_headers(csrf),
        )
        assert mime_res.status_code == 422
        assert mime_res.json()["error"]["code"] == "MIME_MISMATCH"

        # 4. Oversized PNG (> 10 MB) -> 413 Payload Too Large
        big_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 + 1024)
        big_res = client.post(
            "/v1/media/upload",
            files={"file": ("huge.png", big_png, "image/png")},
            headers=_headers(csrf),
        )
        assert big_res.status_code == 413
        assert big_res.json()["error"]["code"] == "FILE_TOO_LARGE"

        # Zero objects written to R2 and zero scan jobs queued
        assert len(storage._objects) == 0
        assert len(queue) == 0


def test_cross_tenant_isolation_report_takedown_and_ttl_purge() -> None:
    """User B gets 404 on User A's assets; report takedown & TTL purge delete R2 objects."""
    with _media_stack() as (client, media_repo, storage, _queue, worker):
        csrf_a, _ = _signup_login_and_reauth(client, "owner-a@example.com")
        up = client.post(
            "/v1/media/upload",
            files={"file": ("private.png", VALID_PNG, "image/png")},
            headers=_headers(csrf_a),
        )
        assert up.status_code == 202
        aid = up.json()["asset_id"]
        asyncio.run(worker.drain_all())

        # Switch to User B -> every route MUST return 404
        client.post("/v1/auth/logout", headers=_headers(csrf_a))
        csrf_b, _ = _signup_login_and_reauth(client, "other-b@example.com")
        assert client.get(f"/v1/media/{aid}").status_code == 404
        assert client.get(f"/v1/media/{aid}/download-url").status_code == 404
        assert (
            client.delete(f"/v1/media/{aid}", headers=_headers(csrf_b)).status_code
            == 404
        )
        assert (
            client.post(
                f"/v1/media/{aid}/report",
                json={"reason": "unsafe_content", "takedown_immediately": True},
                headers=_headers(csrf_b),
            ).status_code
            == 404
        )

        # Switch back to User A -> report with immediate takedown deletes R2 object & returns 410
        client.post("/v1/auth/logout", headers=_headers(csrf_b))
        csrf_a2, _ = _signup_login_and_reauth(client, "owner-a@example.com")
        clean_key = media_repo._assets[aid].object_key
        assert storage.object_exists(clean_key)

        rep = client.post(
            f"/v1/media/{aid}/report",
            json={
                "reason": "unsafe_content",
                "notes": "Immediate removal requested",
                "takedown_immediately": True,
            },
            headers=_headers(csrf_a2),
        )
        assert rep.status_code == 201
        assert rep.json()["status"] == "taken_down"
        assert rep.json()["taken_down"] is True
        assert not storage.object_exists(clean_key)
        assert client.get(f"/v1/media/{aid}/download-url").status_code == 410

        # TTL purge helper check on a second uploaded asset
        up2 = client.post(
            "/v1/media/upload",
            files={"file": ("expiring.csv", VALID_CSV, "text/csv")},
            headers=_headers(csrf_a2),
        )
        aid2 = up2.json()["asset_id"]
        asyncio.run(worker.drain_all())
        asset2 = media_repo._assets[aid2]
        asset2.expires_at = datetime.now(UTC) - timedelta(seconds=5)
        purged = asyncio.run(
            purge_expired_assets(
                user_id=asset2.user_id,
                repo=media_repo,
                storage=storage,
            )
        )
        assert purged == 1
        assert asset2.scan_status == "deleted"
        assert not storage.object_exists(asset2.object_key)
        assert R2_TEST_SECRET not in json.dumps(rep.json())
