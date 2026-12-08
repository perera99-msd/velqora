"""Security tests for Async Video Queue, Idempotency, Orphan Sweeper, Storyboard & Secret Hygiene."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from api.app.workers.video_worker import (
    VideoJobRecord,
    VideoStudioWorker,
    cleanup_expired_media_assets,
    sweep_orphaned_video_jobs,
)
from tests.security.test_auth_flows_and_cookies import ORIGIN
from tests.security.test_studios_image_and_voice import (
    _add_key,
    _register_and_reauth,
    _studio_stack,
)

STUDIO_SENTINEL_SECRET = "E2E_SENTINEL_KEY_STUDIO_9988776655"


@pytest.mark.asyncio
async def test_video_idempotency_bounded_retry_transitions_and_cross_tenant_isolation() -> (
    None
):
    """Verify Idempotency-Key dedup, queued -> running -> succeeded with 503 retry, & 404 isolation."""
    with (
        _studio_stack() as (api_app, media_repo, r2_storage, _scan_q, video_store),
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        csrf_a, reauth_a = _register_and_reauth(client_a, "video-alice@example.com")
        _add_key(
            client_a,
            "google-ai-studio",
            "test-google-key-vid-401",
            csrf_a,
            reauth_a,
        )
        _add_key(client_a, "groq", "test-groq-key-vid-402", csrf_a, reauth_a)
        _add_key(client_a, "bigmodel-cn", "test-bigmodel-key-vid-403", csrf_a, reauth_a)

        csrf_b, reauth_b = _register_and_reauth(client_b, "video-bob@example.com")
        _add_key(
            client_b,
            "google-ai-studio",
            "test-google-key-vid-501",
            csrf_b,
            reauth_b,
        )
        _add_key(client_b, "groq", "test-groq-key-vid-502", csrf_b, reauth_b)

        # 1. Submit async video job with Idempotency-Key; first call -> 202 queued
        sub1 = client_a.post(
            "/v1/studios/video/jobs",
            json={
                "prompt": "aerial drone flight over misty emerald fjord",
                "aspect_ratio": "16:9",
                "duration_seconds": 5,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "Idempotency-Key": "idem-video-fjord-0001",
                "X-Mock-Provider-Scenarios": json.dumps({"bigmodel-cn": "mock-503"}),
            },
        )
        assert sub1.status_code == 202, sub1.text
        job_id = sub1.json()["job_id"]
        assert sub1.json()["status"] == "queued"
        assert sub1.json()["mode"] == "video"
        assert await video_store.queue_length() == 1

        # 2. Duplicate Idempotency-Key returns existing job_id (200) without re-enqueueing
        sub2 = client_a.post(
            "/v1/studios/video/jobs",
            json={
                "prompt": "aerial drone flight over misty emerald fjord",
                "aspect_ratio": "16:9",
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "Idempotency-Key": "idem-video-fjord-0001",
            },
        )
        assert sub2.status_code == 200, sub2.text
        assert sub2.json()["job_id"] == job_id
        assert await video_store.queue_length() == 1

        # 3. Cross-tenant polling check: User B gets 404 on User A's job_id
        cross_poll = client_b.get(f"/v1/studios/video/jobs/{job_id}")
        assert cross_poll.status_code == 404

        # 4. Worker transitions queued -> running -> transient 503 retry -> succeeded
        observed_states: list[tuple[str, int]] = []

        async def _on_transition(rec: VideoJobRecord) -> None:
            observed_states.append((rec.status, rec.retry_count))
            # Flip simulated transient 503 to mock-ok after first retry is scheduled
            if rec.retry_count >= 1:
                rec.mock_scenarios = {"bigmodel-cn": "mock-ok"}
                await video_store.save_job(rec)

        worker = VideoStudioWorker(
            job_store=video_store,
            auth_repo=api_app.state.auth_repo,
            media_repo=media_repo,
            r2_storage=r2_storage,
            multimodal=api_app.state.multimodal_executor,
            base_backoff_seconds=0.01,
            on_transition=_on_transition,
        )
        finished = await worker.process_next()
        assert finished is not None
        assert finished.status == "succeeded"
        assert finished.retry_count == 1
        assert observed_states[0] == ("running", 0)
        assert ("running", 1) in observed_states
        assert observed_states[-1] == ("succeeded", 1)

        # Poll completed job via API -> returns short-lived signed MP4 URL
        poll = client_a.get(f"/v1/studios/video/jobs/{job_id}")
        assert poll.status_code == 200, poll.text
        poll_body = poll.json()
        assert poll_body["status"] == "succeeded"
        assert poll_body["progress_pct"] == 100
        assert poll_body["retry_count"] == 1
        assert poll_body["provider_id"] == "bigmodel-cn"
        assert poll_body["model_id"] == "cogvideox-flash"
        assert poll_body["download_url"].startswith("https://")
        assert 30 <= poll_body["expires_in_seconds"] <= 900


@pytest.mark.asyncio
async def test_storyboard_fallback_alibaba_guard_orphan_sweeper_ttl_cleanup_and_secret_hygiene(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify 4-frame Storyboard Fallback, Alibaba 403 guard, orphan sweeper, TTL purge & zero leaks."""
    with (
        _studio_stack() as (api_app, media_repo, r2_storage, _scan_q, video_store),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        csrf, reauth = _register_and_reauth(client, "storyboard-user@example.com")
        _add_key(client, "google-ai-studio", "test-google-key-sb-601", csrf, reauth)
        _add_key(client, "groq", STUDIO_SENTINEL_SECRET, csrf, reauth)
        _add_key(
            client,
            "cloudflare-workers-ai",
            "test-cloudflare-key-sb-603",
            csrf,
            reauth,
        )

        # 1. User has ZERO video_gen keys -> automatically receives 4-frame Storyboard Fallback!
        sb_res = client.post(
            "/v1/studios/video/jobs",
            json={
                "prompt": "astronaut discovering bioluminescent canyon garden",
                "aspect_ratio": "16:9",
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "idem-storyboard-0001",
            },
        )
        assert sb_res.status_code == 200, sb_res.text
        sb_body = sb_res.json()
        assert sb_body["status"] == "succeeded"
        assert sb_body["mode"] == "storyboard"
        assert len(sb_body["frames"]) == 4
        for idx, frame in enumerate(sb_body["frames"], start=1):
            assert frame["frame_index"] == idx
            assert frame["download_url"].startswith("https://")
            assert 30 <= frame["expires_in_seconds"] <= 900

        # Duplicate Idempotency-Key on storyboard returns cached 4 frames without re-rendering
        sb_dup = client.post(
            "/v1/studios/video/jobs",
            json={"prompt": "astronaut discovering bioluminescent canyon garden"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "idem-storyboard-0001",
            },
        )
        assert sb_dup.status_code == 200
        assert sb_dup.json()["job_id"] == sb_body["job_id"]

        # 2. Alibaba Cloud Free-Quota Guard: add Alibaba key and test 403 vs 202
        _add_key(
            client,
            "alibaba-model-studio-sg",
            "test-alibaba-key-sb-604",
            csrf,
            reauth,
        )
        ali_403_explicit = client.post(
            "/v1/studios/video/jobs",
            json={
                "prompt": "bamboo forest rain",
                "model_id": "wan-2.5-t2v",
                "acknowledge_free_quota_terms": False,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "idem-0003",
            },
        )
        assert ali_403_explicit.status_code == 403, ali_403_explicit.text
        assert (
            ali_403_explicit.json()["error"]["code"] == "terms_acknowledgment_required"
        )

        # Auto mode where Alibaba is the ONLY configured video_gen key without ack -> 403
        ali_403_auto = client.post(
            "/v1/studios/video/jobs",
            json={
                "prompt": "bamboo forest rain",
                "model_id": "auto",
                "acknowledge_free_quota_terms": False,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "idem-0004",
            },
        )
        assert ali_403_auto.status_code == 403
        assert ali_403_auto.json()["error"]["code"] == "terms_acknowledgment_required"

        # With acknowledge_free_quota_terms=true -> accepted 202 queued!
        ali_202 = client.post(
            "/v1/studios/video/jobs",
            json={
                "prompt": "bamboo forest rain",
                "model_id": "wan-2.5-t2v",
                "acknowledge_free_quota_terms": True,
                "max_duration_seconds": 30,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "Idempotency-Key": "idem-0005",
            },
        )
        assert ali_202.status_code == 202, ali_202.text
        stuck_job_id = ali_202.json()["job_id"]

        # 3. Orphan Sweeper: simulate stuck `running` job started 120s ago (max_duration=30s)
        stuck_rec = await video_store.get_job_for_worker(stuck_job_id)
        assert stuck_rec is not None
        past_start = datetime.now(UTC) - timedelta(seconds=120)
        stuck_rec.status = "running"
        stuck_rec.started_at = past_start.isoformat()
        await video_store.save_job(stuck_rec)

        swept_count = await sweep_orphaned_video_jobs(
            video_store, now=datetime.now(UTC)
        )
        assert swept_count == 1

        swept_poll = client.get(f"/v1/studios/video/jobs/{stuck_job_id}")
        assert swept_poll.status_code == 200
        assert swept_poll.json()["status"] == "timed_out"
        assert swept_poll.json()["error_code"] == "ORPHANED_JOB_TIMEOUT"

        # 4. R2 TTL Lifecycle Cleanup: expire one storyboard frame and verify purge
        first_frame_id = sb_body["frames"][0]["asset_id"]
        first_asset = media_repo._assets[first_frame_id]
        expired_key = first_asset.object_key
        assert r2_storage.object_exists(expired_key)
        first_asset.expires_at = datetime.now(UTC) - timedelta(minutes=5)

        purged = await cleanup_expired_media_assets(
            media_repo=media_repo,
            r2_storage=r2_storage,
            as_of=datetime.now(UTC),
        )
        assert purged == 1
        assert not r2_storage.object_exists(expired_key)
        assert media_repo._assets[first_frame_id].scan_status == "deleted"

        # 5. Secret Hygiene Verification: sentinel key NEVER appears in job store, DB, or logs
        for raw_job_json in await video_store.inspect_raw_payloads():
            assert STUDIO_SENTINEL_SECRET not in raw_job_json

        for asset_rec in media_repo._assets.values():
            serialized_asset: dict[str, Any] = asset_rec.to_public_dict()
            assert STUDIO_SENTINEL_SECRET not in json.dumps(serialized_asset)
            assert STUDIO_SENTINEL_SECRET not in asset_rec.object_key

        captured = capsys.readouterr()
        assert STUDIO_SENTINEL_SECRET not in captured.out
        assert STUDIO_SENTINEL_SECRET not in captured.err
