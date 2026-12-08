"""Security & failover tests for Image Studio and Voice & Audio Studio (Sprint 4 Part B)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from app.core.anomaly import (
    DecryptRateMonitor,
    InMemorySlidingWindowCounter,
    LoggingAlertSink,
)
from app.core.config import BrokerSettings
from app.core.service_auth import InMemoryReplayStore
from app.db.repository import InMemoryVaultRepository
from app.main import create_app as create_broker_app
from conftest import StubLocalKms, export_ed25519_private_b64, generate_ed25519_pair
from fastapi.testclient import TestClient

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.db.media_repository import InMemoryMediaRepository
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from api.app.storage.r2_client import InMemoryR2StorageClient
from api.app.workers.clamav_scanner import (
    ClamAVScannerWorker,
    ClamAVScanResult,
    InMemoryScanQueue,
)
from api.app.workers.video_worker import InMemoryVideoJobStore
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]


class _AlwaysCleanClamClient:
    async def scan_bytes(self, data: bytes) -> ClamAVScanResult:
        del data
        return ClamAVScanResult(clean=True, signature=None)


class _AlwaysInfectedClamClient:
    async def scan_bytes(self, data: bytes) -> ClamAVScanResult:
        del data
        return ClamAVScanResult(clean=False, signature="Eicar-Test-Signature")


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s4_studios"
    cached = sys.modules.get(mod_name)
    if cached is not None:
        return cached
    target = REPO_ROOT / "mock-server" / "app" / "main.py"
    spec = importlib.util.spec_from_file_location(mod_name, target)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


@contextmanager
def _studio_stack() -> Iterator[
    tuple[
        Any,
        InMemoryMediaRepository,
        InMemoryR2StorageClient,
        InMemoryScanQueue,
        InMemoryVideoJobStore,
    ]
]:
    mock_srv = _load_mock_server()
    mock_transport = httpx.ASGITransport(app=mock_srv.app)

    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    broker_app = create_broker_app(
        cfg=BrokerSettings(service_auth_public_key=pub_b64),
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=400,
            global_threshold=1000,
        ),
    )

    media_repo = InMemoryMediaRepository()
    r2_storage = InMemoryR2StorageClient()
    scan_queue = InMemoryScanQueue()
    video_store = InMemoryVideoJobStore()

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_max_failover_attempts=4,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=InMemoryAuthRepository(metadata_source=vault_repo),
        media_repo=media_repo,
        r2_storage=r2_storage,
        scan_queue=scan_queue,
        video_job_store=video_store,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=mock_transport,
    )
    with TestClient(broker_app):
        yield api_app, media_repo, r2_storage, scan_queue, video_store


def _register_and_reauth(client: TestClient, email: str) -> tuple[str, str]:
    pwd = "CorrectHorseBattery99!"
    client.post(
        "/v1/auth/signup",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    login = client.post(
        "/v1/auth/login",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert login.status_code == 200
    csrf = str(login.json()["csrf_token"])
    reauth = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": pwd},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth.status_code == 200
    body = reauth.json()
    return str(body["csrf_token"]), str(body["reauth_token"])


def _add_key(
    client: TestClient, provider_id: str, api_key: str, csrf: str, reauth: str
) -> str:
    res = client.post(
        "/v1/keys",
        json={"provider_id": provider_id, "api_key": api_key},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Reauth-Token": reauth},
    )
    assert res.status_code == 201, res.text
    return str(res.json()["key_id"])


def test_image_studio_enhance_failover_variations_gallery_isolation_and_compat_guard() -> (
    None
):
    """Verify prompt enhancer, 429 image_gen failover, R2 <=900s URLs, gallery isolation & 422 guard."""
    with (
        _studio_stack() as (api_app, _media_repo, r2_storage, _scan_q, _vid_store),
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        csrf_a, reauth_a = _register_and_reauth(client_a, "image-alice@example.com")
        _add_key(
            client_a,
            "google-ai-studio",
            "test-google-key-alice-101",
            csrf_a,
            reauth_a,
        )
        _add_key(client_a, "groq", "test-groq-key-alice-102", csrf_a, reauth_a)
        _add_key(
            client_a,
            "cloudflare-workers-ai",
            "test-cloudflare-key-alice-103",
            csrf_a,
            reauth_a,
        )
        _add_key(client_a, "runware", "test-runware-key-alice-104", csrf_a, reauth_a)

        csrf_b, reauth_b = _register_and_reauth(client_b, "image-bob@example.com")
        _add_key(
            client_b,
            "google-ai-studio",
            "test-google-key-bob-201",
            csrf_b,
            reauth_b,
        )
        _add_key(client_b, "groq", "test-groq-key-bob-202", csrf_b, reauth_b)
        _add_key(
            client_b,
            "cloudflare-workers-ai",
            "test-cloudflare-key-bob-203",
            csrf_b,
            reauth_b,
        )

        # 1. Prompt Enhancer via user's healthy text LLM key
        enh = client_a.post(
            "/v1/studios/image/enhance-prompt",
            json={
                "prompt": "futuristic observatory above clouds",
                "style_preset": "solarpunk cinema",
                "aspect_ratio": "16:9",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert enh.status_code == 200, enh.text
        enh_body = enh.json()
        assert "futuristic observatory" in enh_body["enhanced_prompt"]
        assert enh_body["provider_id"] in {
            "google-ai-studio",
            "groq",
            "cloudflare-workers-ai",
        }

        # 2. Blocking text-only model in Image Studio pre-socket (422 INCOMPATIBLE_MODEL)
        blocked = client_a.post(
            "/v1/studios/image/generate",
            json={
                "prompt": "mountain lake at dawn",
                "aspect_ratio": "1:1",
                "model_id": "gemini-3.8-flash",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert blocked.status_code == 422, blocked.text
        err = blocked.json()["error"]
        assert err["code"] == "INCOMPATIBLE_MODEL"
        assert "image_gen" in err["missing_capabilities"]
        assert "@cf/black-forest-labs/flux-1-schnell" in err["compatible_models"]

        # 3. Image generation with 429 failover: Cloudflare 429 -> Runware 200
        gen_a = client_a.post(
            "/v1/studios/image/generate",
            json={
                "prompt": enh_body["enhanced_prompt"],
                "aspect_ratio": "16:9",
                "style_preset": "solarpunk cinema",
                "model_id": "auto",
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {"cloudflare-workers-ai": "mock-429-rpm", "runware": "mock-ok"}
                ),
            },
        )
        assert gen_a.status_code == 201, gen_a.text
        gen_a_body = gen_a.json()
        assert gen_a_body["provider_id"] == "runware"
        assert gen_a_body["model_id"] == "runware:100@1"
        assert 30 <= gen_a_body["expires_in_seconds"] <= 900
        assert gen_a_body["download_url"].startswith("https://")
        assert gen_a_body["asset"]["studio_type"] == "image"
        assert gen_a_body["asset"]["scan_status"] == "clean"
        assert gen_a_body["velqora_meta"]["failover_count"] == 1

        # Verify binary stored under private users/{user_id}/{asset_id}/... prefix
        aid_a = gen_a_body["asset_id"]
        matching_keys = [k for k in r2_storage._objects if f"/{aid_a}/" in k]
        assert len(matching_keys) == 1
        assert matching_keys[0].startswith("users/")

        # 4. Variations on owned image + 404 when User B attempts variation on User A's image
        cross_var = client_b.post(
            f"/v1/studios/image/{aid_a}/variations",
            json={"prompt": "evening snow lighting"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        assert cross_var.status_code == 404

        own_var = client_a.post(
            f"/v1/studios/image/{aid_a}/variations",
            json={"prompt": "golden hour dramatic clouds", "aspect_ratio": "4:3"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert own_var.status_code == 201, own_var.text
        assert own_var.json()["asset_id"] != aid_a

        # User B generates 1 separate image
        gen_b = client_b.post(
            "/v1/studios/image/generate",
            json={"prompt": "minimalist ceramic vase", "aspect_ratio": "1:1"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        assert gen_b.status_code == 201
        aid_b = gen_b.json()["asset_id"]

        # 5. Tenant-isolated Gallery check: User A sees only their 2 images, never User B's
        gal_a = client_a.get("/v1/studios/image/gallery")
        assert gal_a.status_code == 200
        gal_a_body = gal_a.json()
        assert gal_a_body["total"] == 2
        ids_a = {item["asset_id"] for item in gal_a_body["items"]}
        assert aid_a in ids_a
        assert aid_b not in ids_a
        assert all(
            30 <= item["expires_in_seconds"] <= 900 for item in gal_a_body["items"]
        )

        gal_b = client_b.get("/v1/studios/image/gallery")
        assert gal_b.status_code == 200
        assert gal_b.json()["total"] == 1
        assert gal_b.json()["items"][0]["asset_id"] == aid_b


@pytest.mark.asyncio
async def test_voice_stt_quarantine_gate_and_tts_multilingual_failover() -> None:
    """STT blocks pending_scan (409) & infected (422), succeeds on clean; TTS outputs mp3/wav."""
    wav_upload = (
        b"RIFF,\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00"
        b"\x40\x1f\x00\x00\x80>\x00\x00\x02\x00\x10\x00data\x08\x00\x00\x00"
        b"\x00\x00\x00\x00\x00\x00\x00\x00"
    )
    with (
        _studio_stack() as (api_app, media_repo, r2_storage, scan_queue, _vid_store),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        csrf, reauth = _register_and_reauth(client, "voice-studio@example.com")
        _add_key(client, "google-ai-studio", "test-google-key-voice-301", csrf, reauth)
        _add_key(client, "groq", "test-groq-key-voice-302", csrf, reauth)
        _add_key(client, "deepgram", "test-deepgram-key-voice-303", csrf, reauth)
        _add_key(client, "sarvam-ai", "test-sarvam-key-voice-304", csrf, reauth)

        # Upload 1 -> keep pending_scan -> STT MUST reject with 409
        up_pending = client.post(
            "/v1/media/upload",
            files={"file": ("meeting-note.wav", wav_upload, "audio/wav")},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert up_pending.status_code == 202, up_pending.text
        pending_id = up_pending.json()["asset_id"]

        res_409 = client.post(
            "/v1/studios/voice/stt",
            json={"asset_id": pending_id, "summarize": True},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_409.status_code == 409
        assert res_409.json()["error"]["code"] == "SCAN_PENDING"

        # Scan Upload 1 as INFECTED -> STT MUST reject with 422
        infected_worker = ClamAVScannerWorker(
            queue=scan_queue,
            repo=media_repo,
            storage=r2_storage,
            clamav=_AlwaysInfectedClamClient(),
        )
        await infected_worker.drain_once()

        res_422 = client.post(
            "/v1/studios/voice/stt",
            json={"asset_id": pending_id, "summarize": True},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_422.status_code == 422
        assert res_422.json()["error"]["code"] == "ASSET_QUARANTINED"

        # Upload 2 -> scan CLEAN -> STT succeeds with 429 failover (Groq 429 -> Deepgram 200)
        up_clean = client.post(
            "/v1/media/upload",
            files={"file": ("clean-standup.wav", wav_upload, "audio/wav")},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert up_clean.status_code == 202
        clean_id = up_clean.json()["asset_id"]

        clean_worker = ClamAVScannerWorker(
            queue=scan_queue,
            repo=media_repo,
            storage=r2_storage,
            clamav=_AlwaysCleanClamClient(),
        )
        await clean_worker.drain_once()

        res_stt = client.post(
            "/v1/studios/voice/stt",
            json={"asset_id": clean_id, "language": "en", "summarize": True},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {"groq": "mock-429-rpm", "deepgram": "mock-ok"}
                ),
            },
        )
        assert res_stt.status_code == 200, res_stt.text
        stt_data = res_stt.json()
        assert "VELQORA mock studio transcript" in stt_data["transcript"]
        assert stt_data["summary"]
        assert len(stt_data["action_items"]) >= 1
        assert stt_data["provider_id"] == "deepgram"
        assert stt_data["model_id"] == "nova-3"

        # TTS 1: English MP3 with failover (Groq 429 -> Deepgram Aura-2)
        res_mp3 = client.post(
            "/v1/studios/voice/tts",
            json={
                "text": "Welcome to VELQORA Voice Studio.",
                "voice_id": "en-alloy",
                "format": "mp3",
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {"groq": "mock-429-rpm", "deepgram": "mock-ok"}
                ),
            },
        )
        assert res_mp3.status_code == 201, res_mp3.text
        mp3_body = res_mp3.json()
        assert mp3_body["format"] == "mp3"
        assert mp3_body["provider_id"] == "deepgram"
        assert mp3_body["model_id"] == "aura-2"
        assert mp3_body["asset"]["studio_type"] == "audio_tts"
        assert 30 <= mp3_body["expires_in_seconds"] <= 900

        # TTS 2: Indic WAV voice (`hi-anushka`) automatically routes to Sarvam Bulbul v2
        res_wav = client.post(
            "/v1/studios/voice/tts",
            json={
                "text": "नमस्ते, वेलकोरा वॉयस स्टूडियो में आपका स्वागत है।",
                "voice_id": "hi-anushka",
                "format": "wav",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_wav.status_code == 201, res_wav.text
        wav_body = res_wav.json()
        assert wav_body["format"] == "wav"
        assert wav_body["provider_id"] == "sarvam-ai"
        assert wav_body["model_id"] == "bulbul:v2"
        assert wav_body["asset"]["mime_type"] == "audio/wav"
