"""Unit & API tests for sub-150ms IntentClassifier, Compatibility Guard & Provider Terms."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from api.app.gateway.intent import AttachmentHint, IntentClassifier
from api.app.gateway.registry import get_provider_catalog_map
from api.app.gateway.router import (
    AutoRouter,
    InMemoryProviderHealthTracker,
    UserActiveKey,
)
from tests.security.test_auth_flows_and_cookies import ORIGIN
from tests.security.test_chat_failover_and_gate import (
    SENTINEL,
    _add_key,
    _integrated_chat_stack,
    _signup_login_and_reauth,
)


def _headers(csrf: str) -> dict[str, str]:
    return {"Origin": ORIGIN, "X-CSRF-Token": csrf}


def test_intent_classifier_all_studios_under_150ms_with_and_without_keys() -> None:
    """Verify deterministic <150ms classification for image, video, data, STT, TTS."""
    catalog = get_provider_catalog_map()
    clf = IntentClassifier(catalog)

    # User with only Groq (has text, coding, stt, tts — no image_gen or video_gen)
    groq_only = [UserActiveKey(key_id="k1", provider_id="groq", status="active")]
    # User with Groq + Cloudflare Workers AI (image_gen) + Agnes AI (video_gen)
    full_keys = [
        UserActiveKey(key_id="k1", provider_id="groq", status="active"),
        UserActiveKey(
            key_id="k2", provider_id="cloudflare-workers-ai", status="active"
        ),
        UserActiveKey(key_id="k3", provider_id="agnes-ai", status="active"),
    ]

    cases = [
        (
            "Generate an image of a cyberpunk skyline at dusk",
            (),
            "image_gen",
            "image_studio",
        ),
        (
            "Create a short video clip of waves crashing on a beach",
            (),
            "video_gen",
            "video_studio",
        ),
        (
            "Analyze this sales spreadsheet",
            (AttachmentHint(filename="q4_revenue.xlsx"),),
            "data_analysis",
            "data_analyst",
        ),
        (
            "Please parse my CSV dataset and build a pivot table",
            (AttachmentHint(filename="metrics.csv", content_type="text/csv"),),
            "data_analysis",
            "data_analyst",
        ),
        (
            "Transcribe this podcast interview for me",
            (AttachmentHint(filename="episode1.mp3", content_type="audio/mpeg"),),
            "audio_stt",
            "voice_studio",
        ),
        (
            "Generate a spoken voiceover for this product demo",
            (),
            "audio_tts",
            "voice_studio",
        ),
    ]

    for prompt, attachments, expected_intent, expected_agent in cases:
        t0 = time.perf_counter()
        res_full = clf.classify(
            agent_mode="general",
            prompt=prompt,
            user_keys=full_keys,
            attachments=attachments,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 150.0, f"Classifier took {elapsed_ms:.2f}ms (>150ms)"
        assert res_full is not None
        assert res_full.intent == expected_intent
        assert res_full.target_agent == expected_agent
        assert res_full.has_compatible_key is True
        assert res_full.cta_route == f"/workspace?agent={expected_agent}"
        assert res_full.cta_label is not None and "Open in " in res_full.cta_label
        assert res_full.onboarding_route is None

    # Missing-key guided card check (image_gen and video_gen with groq_only)
    img_missing = clf.classify(
        agent_mode="general",
        prompt="Draw a logo for VELQORA",
        user_keys=groq_only,
    )
    assert img_missing is not None
    assert img_missing.intent == "image_gen"
    assert img_missing.has_compatible_key is False
    assert img_missing.onboarding_route == "/onboarding"
    assert len(img_missing.recommended_providers) >= 1
    assert "cloudflare-workers-ai" in img_missing.recommended_providers

    vid_missing = clf.classify(
        agent_mode="general",
        prompt="Generate a 5 second animation clip",
        user_keys=groq_only,
    )
    assert vid_missing is not None
    assert vid_missing.intent == "video_gen"
    assert vid_missing.has_compatible_key is False
    assert vid_missing.onboarding_route == "/onboarding"
    assert len(vid_missing.recommended_providers) >= 1

    # Non-general mode must NOT redirect
    assert (
        clf.classify(
            agent_mode="coding",
            prompt="Generate an image of a tree",
            user_keys=full_keys,
        )
        is None
    )

    # Normal text prompt returns None
    assert (
        clf.classify(
            agent_mode="general",
            prompt="Explain how TCP three-way handshake works",
            user_keys=full_keys,
        )
        is None
    )


def test_hard_execution_guard_blocks_incompatible_manual_model_before_outbound_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forcing a text-only model on a vision/image request returns 422 with zero outbound calls."""
    outbound_calls: list[str] = []

    async def _fail_if_called(self: Any, request: httpx.Request) -> httpx.Response:
        outbound_calls.append(str(request.url))
        raise AssertionError(
            "Outbound provider call MUST NOT execute on incompatible model"
        )

    with _integrated_chat_stack() as (client, _vault_repo, _health):
        csrf, reauth = _signup_login_and_reauth(client, "guard@example.com")
        _add_key(client, csrf=csrf, reauth=reauth, provider_id="groq", api_key=SENTINEL)
        _add_key(
            client,
            csrf=csrf,
            reauth=reauth,
            provider_id="google-ai-studio",
            api_key="test-google-key-9999",
        )

        # Spy on AsyncClient.send to guarantee zero outbound provider traffic
        monkeypatch.setattr(httpx.AsyncClient, "send", _fail_if_called)

        # 1. Force text-only model (openai/gpt-oss-120b) in vision mode
        res_vision = client.post(
            "/v1/chat/completions",
            json={
                "model": "openai/gpt-oss-120b",
                "agent_mode": "vision",
                "messages": [{"role": "user", "content": "Describe this image"}],
            },
            headers=_headers(csrf),
        )
        assert res_vision.status_code == 422
        err_v = res_vision.json()["error"]
        assert err_v["code"] == "INCOMPATIBLE_MODEL"
        assert "vision_in" in err_v["missing_capabilities"]
        assert err_v["auto_mode_available"] is True
        assert any("gemini" in m or "qwen" in m for m in err_v["compatible_models"])
        assert "Auto Mode" in err_v["message"]
        assert outbound_calls == []

        # 2. Force text-only model with an image attachment in general mode
        res_att = client.post(
            "/v1/chat/completions",
            json={
                "model": "openai/gpt-oss-120b",
                "agent_mode": "general",
                "attachments": [
                    {"filename": "diagram.png", "content_type": "image/png"}
                ],
                "messages": [
                    {"role": "user", "content": "What does this diagram show?"}
                ],
            },
            headers=_headers(csrf),
        )
        assert res_att.status_code == 422
        assert res_att.json()["error"]["code"] == "INCOMPATIBLE_MODEL"
        assert "vision_in" in res_att.json()["error"]["missing_capabilities"]
        assert outbound_calls == []

        # 3. Force text-only model in image_studio mode
        res_img = client.post(
            "/v1/chat/completions",
            json={
                "model": "openai/gpt-oss-120b",
                "agent_mode": "image_studio",
                "messages": [{"role": "user", "content": "Draw a mountain"}],
            },
            headers=_headers(csrf),
        )
        assert res_img.status_code == 422
        assert res_img.json()["error"]["code"] == "INCOMPATIBLE_MODEL"
        assert "image_gen" in res_img.json()["error"]["missing_capabilities"]
        assert outbound_calls == []


def test_models_catalog_exposes_provider_term_badges() -> None:
    """Verify GET /v1/models exposes normalized provider_terms across all providers & models."""
    with _integrated_chat_stack() as (client, _vault_repo, _health):
        res = client.get("/v1/models")
        assert res.status_code == 200
        body = res.json()
        by_pid = {p["provider_id"]: p for p in body["providers"]}

        groq_terms = by_pid["groq"]["provider_terms"]
        assert groq_terms["training_policy"] == "zero_training"
        assert groq_terms["commercial_ok"] is True
        assert groq_terms["prototyping_only"] is False
        assert len(groq_terms["quota_note"]) > 0

        nim_terms = by_pid["nvidia-nim"]["provider_terms"]
        assert nim_terms["prototyping_only"] is True
        assert nim_terms["commercial_ok"] is False

        google_terms = by_pid["google-ai-studio"]["provider_terms"]
        assert google_terms["training_policy"] == "trains_on_free_data"

        # Every model item must also include provider_terms
        for mod in body["models"]:
            terms = mod["provider_terms"]
            assert {
                "training_policy",
                "commercial_ok",
                "prototyping_only",
                "quota_note",
            } <= set(terms.keys())


def test_router_compatibility_guard_direct() -> None:
    """Direct unit check on AutoRouter.check_manual_model_compatibility."""
    catalog = get_provider_catalog_map()
    router = AutoRouter(catalog=catalog, health_tracker=InMemoryProviderHealthTracker())
    keys = [
        UserActiveKey(key_id="k1", provider_id="groq", status="active"),
        UserActiveKey(key_id="k2", provider_id="google-ai-studio", status="active"),
    ]
    # Compatible vision model passes cleanly
    router.check_manual_model_compatibility(
        user_keys=keys,
        model="gemini-3.8-flash",
        agent_mode="vision",
    )
    # Auto mode always passes
    router.check_manual_model_compatibility(
        user_keys=keys,
        model="auto",
        agent_mode="vision",
    )
