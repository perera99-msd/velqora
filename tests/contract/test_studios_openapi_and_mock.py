"""OpenAPI 3.1 contract & mock-server multimodal tests for Sprint 4 Part B."""

from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path
from typing import Any

import yaml
from fastapi.testclient import TestClient
from openapi_spec_validator import validate

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s4_contract"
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


def test_openapi_v1_multimodal_studios_contract_is_valid() -> None:
    """Validate OpenAPI 3.1 spec and verify all Image, Voice, and Async Video Studio schemas."""
    spec_path = REPO_ROOT / "docs" / "openapi" / "v1.yaml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    validate(spec)

    paths = spec["paths"]
    expected_paths = {
        "/v1/studios/image/enhance-prompt": {"post"},
        "/v1/studios/image/generate": {"post"},
        "/v1/studios/image/{asset_id}/variations": {"post"},
        "/v1/studios/image/gallery": {"get"},
        "/v1/studios/voice/stt": {"post"},
        "/v1/studios/voice/tts": {"post"},
        "/v1/studios/video/jobs": {"post"},
        "/v1/studios/video/jobs/{job_id}": {"get"},
    }
    for path_key, methods in expected_paths.items():
        assert path_key in paths, f"Missing OpenAPI path {path_key}"
        for method in methods:
            assert method in paths[path_key], f"Missing {method.upper()} on {path_key}"

    schemas = spec["components"]["schemas"]
    for schema_name in (
        "ImagePromptEnhanceRequest",
        "ImagePromptEnhanceResponse",
        "ImageGenerateRequest",
        "ImageVariationRequest",
        "StudioImageAssetItem",
        "ImageGalleryResponse",
        "VoiceSttRequest",
        "VoiceSttResponse",
        "VoiceTtsRequest",
        "VoiceTtsResponse",
        "VideoStudioJobCreateRequest",
        "StoryboardFrameItem",
        "VideoStudioJobResponse",
    ):
        assert schema_name in schemas, f"Missing OpenAPI component schema {schema_name}"


def test_mock_server_multimodal_provider_and_studio_endpoints() -> None:
    """Verify deterministic mock-server multimodal provider routes, 429 simulation, and stubs."""
    mock_srv = _load_mock_server()
    with TestClient(mock_srv.app) as client:
        # Provider image generation + simulated 429
        img_429 = client.post(
            "/v1/images/generations",
            json={"model": "flux", "prompt": "test"},
            headers={"X-Mock-Scenario": "mock-429-rpm"},
        )
        assert img_429.status_code == 429

        img_ok = client.post(
            "/v1/images/generations", json={"model": "flux", "prompt": "castle"}
        )
        assert img_ok.status_code == 200
        raw_png = base64.b64decode(img_ok.json()["data"][0]["b64_json"])
        assert raw_png.startswith(b"\x89PNG\r\n\x1a\n")

        # Provider STT + TTS (mp3 and wav) + Video MP4
        stt_ok = client.post("/v1/audio/transcriptions")
        assert stt_ok.status_code == 200
        assert "transcript" in stt_ok.json()["text"].lower()

        tts_mp3 = client.post(
            "/v1/audio/speech",
            json={"model": "orpheus", "input": "hello", "response_format": "mp3"},
        )
        assert tts_mp3.status_code == 200
        assert tts_mp3.content.startswith(b"ID3")

        tts_wav = client.post(
            "/v1/audio/speech",
            json={"model": "bulbul:v2", "input": "namaste", "response_format": "wav"},
        )
        assert tts_wav.status_code == 200
        assert tts_wav.content.startswith(b"RIFF")

        vid_ok = client.post("/v1/videos/generations", json={"prompt": "ocean waves"})
        assert vid_ok.status_code == 200
        raw_mp4 = base64.b64decode(vid_ok.json()["data"][0]["b64_json"])
        assert b"ftypmp42" in raw_mp4

        # Public studio contract stubs & idempotency
        vid_sub1 = client.post(
            "/v1/studios/video/jobs",
            json={"prompt": "sunrise timelapse"},
            headers={"Idempotency-Key": "mock-idem-9999"},
        )
        assert vid_sub1.status_code == 202
        vid_sub2 = client.post(
            "/v1/studios/video/jobs",
            json={"prompt": "sunrise timelapse"},
            headers={"Idempotency-Key": "mock-idem-9999"},
        )
        assert vid_sub2.status_code == 200
        assert vid_sub2.json()["job_id"] == vid_sub1.json()["job_id"]
