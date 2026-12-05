"""Tests for OpenAI-compatible, Gemini, and Anthropic adapters, mock-server, and GET /v1/models."""

from __future__ import annotations

import importlib.util
import logging
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from api.app.core.config import GatewaySettings
from api.app.core.logging import RedactingJsonFormatter
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.gateway.adapters import (
    AnthropicAdapter,
    ChatMessage,
    GeminiAdapter,
    NormalizedChatRequest,
    OpenAICompatAdapter,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
    get_adapter_for_provider,
)
from api.app.gateway.egress import EgressGuard
from api.app.gateway.registry import get_provider_catalog_map
from api.app.gateway.secrets import SecretStr
from api.app.main import create_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
SENTINEL = "gsk_SENTINEL_0123456789abcdef"


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s2_adapters"
    if mod_name in sys.modules:
        return sys.modules[mod_name].app
    spec = importlib.util.spec_from_file_location(
        mod_name,
        REPO_ROOT / "mock-server" / "app" / "main.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod.app


@pytest.mark.asyncio
async def test_all_three_adapters_complete_and_stream_against_mock_server() -> None:
    mock_app = _load_mock_server()
    transport = httpx.ASGITransport(app=mock_app)
    guard = EgressGuard(
        app_env="test",
        registry_dir=REPO_ROOT / "registry",
        mock_provider_url="http://mock-server.test",
    )
    catalog = get_provider_catalog_map(REPO_ROOT / "registry")

    cases = [
        ("groq", OpenAICompatAdapter, "openai/gpt-oss-120b"),
        ("openrouter-free", OpenAICompatAdapter, "deepseek/deepseek-r1:free"),
        ("google-ai-studio", GeminiAdapter, "gemini-3.8-flash"),
        ("anthropic", AnthropicAdapter, "claude-sonnet-4-5"),
    ]

    for pid, expected_cls, model in cases:
        adapter = get_adapter_for_provider(
            provider_id=pid,
            catalog=catalog,
            egress=guard,
            mock_provider_url="http://mock-server.test",
            transport=transport,
        )
        assert isinstance(adapter, expected_cls)

        req = NormalizedChatRequest(
            provider_id=pid,
            model=model,
            messages=[
                ChatMessage(role="system", content="Be concise."),
                ChatMessage(role="user", content="Hello VELQORA"),
            ],
            temperature=0.2,
            max_tokens=128,
        )
        key = SecretStr(SENTINEL)
        comp = await adapter.complete(req, api_key=key, request_id=f"req-comp-{pid}")
        assert comp.provider_id == pid
        assert "healthy" in comp.content.lower()
        assert comp.finish_reason == "stop"
        assert comp.usage.total_tokens > 0

        # Streaming SSE round-trip
        chunks = [
            chunk
            async for chunk in adapter.stream(
                req, api_key=key, request_id=f"req-stream-{pid}"
            )
        ]
        joined = "".join(c.delta for c in chunks)
        assert "VELQORA" in joined
        assert any(c.finish_reason == "stop" for c in chunks)


@pytest.mark.asyncio
async def test_normalized_errors_and_zero_sentinel_leak_across_adapters(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    mock_app = _load_mock_server()
    transport = httpx.ASGITransport(app=mock_app)
    guard = EgressGuard(
        app_env="test",
        registry_dir=REPO_ROOT / "registry",
        mock_provider_url="http://mock-server.test",
    )
    catalog = get_provider_catalog_map(REPO_ROOT / "registry")
    key = SecretStr(SENTINEL)
    exc_strings: list[str] = []

    for pid in ("groq", "google-ai-studio", "anthropic"):
        adapter = get_adapter_for_provider(
            provider_id=pid,
            catalog=catalog,
            egress=guard,
            mock_provider_url="http://mock-server.test",
            transport=transport,
        )

        # 401 & 403 -> ProviderAuthError
        for sc in ("mock-401", "mock-403"):
            with pytest.raises(ProviderAuthError) as auth_exc:
                await adapter.complete(
                    NormalizedChatRequest(
                        provider_id=pid,
                        model="test-model",
                        messages=[ChatMessage(role="user", content="hi")],
                        mock_scenario=sc,
                    ),
                    api_key=key,
                    request_id=f"req-{sc}",
                )
            exc_strings.append(str(auth_exc.value))

        # 429 -> ProviderRateLimitError with integer retry_after
        with pytest.raises(ProviderRateLimitError) as rl_exc:
            await adapter.complete(
                NormalizedChatRequest(
                    provider_id=pid,
                    model="test-model",
                    messages=[ChatMessage(role="user", content="hi")],
                    mock_scenario="mock-429-rpm",
                ),
                api_key=key,
                request_id="req-429",
            )
        assert rl_exc.value.retry_after is not None and rl_exc.value.retry_after >= 1
        exc_strings.append(str(rl_exc.value))

        # 503 -> ProviderUpstreamError
        with pytest.raises(ProviderUpstreamError) as up_exc:
            await adapter.complete(
                NormalizedChatRequest(
                    provider_id=pid,
                    model="test-model",
                    messages=[ChatMessage(role="user", content="hi")],
                    mock_scenario="mock-503",
                ),
                api_key=key,
                request_id="req-503",
            )
        exc_strings.append(str(up_exc.value))

        # Mid-stream error -> partial delta yielded, then ProviderUpstreamError raised
        partial: list[str] = []
        with pytest.raises(ProviderUpstreamError) as mid_exc:
            async for ch in adapter.stream(
                NormalizedChatRequest(
                    provider_id=pid,
                    model="test-model",
                    messages=[ChatMessage(role="user", content="hi")],
                    stream=True,
                    mock_scenario="mock-midstream-error",
                ),
                api_key=key,
                request_id="req-midstream",
            ):
                partial.append(ch.delta)
        assert "".join(partial).startswith("Partial")
        exc_strings.append(str(mid_exc.value))

    # Timeout -> ProviderTimeoutError
    def _timeout_transport(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"Timeout holding {SENTINEL}", request=request)

    timeout_adapter = get_adapter_for_provider(
        provider_id="groq",
        catalog=catalog,
        egress=guard,
        mock_provider_url="http://mock-server.test",
        transport=httpx.MockTransport(_timeout_transport),
    )
    with pytest.raises(ProviderTimeoutError) as to_exc:
        await timeout_adapter.complete(
            NormalizedChatRequest(
                provider_id="groq",
                model="test-model",
                messages=[ChatMessage(role="user", content="hi")],
            ),
            api_key=key,
            request_id="req-timeout",
        )
    exc_strings.append(str(to_exc.value))

    for exc_msg in exc_strings:
        assert SENTINEL not in exc_msg

    fmt = RedactingJsonFormatter()
    for record in caplog.records:
        assert SENTINEL not in fmt.format(record)


def test_get_v1_models_catalog_and_user_key_availability() -> None:
    cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        registry_dir=REPO_ROOT / "registry",
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    from datetime import UTC, datetime

    from api.app.db.auth_repository import KeyMetadataRecord

    class _MetaSource:
        def __init__(self) -> None:
            self.key_metadata: dict[str, KeyMetadataRecord] = {}

    meta_source = _MetaSource()
    repo = InMemoryAuthRepository(metadata_source=meta_source)
    app = create_app(
        cfg=cfg,
        auth_repo=repo,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )

    with TestClient(app, base_url="https://testserver") as client:
        # Unauthenticated catalog still serves validated models & overflow zero_key_pool availability
        anon = client.get("/v1/models")
        assert anon.status_code == 200
        data = anon.json()
        assert data["catalog_version"] == "2026.12.0"
        assert len(data["providers"]) == 24
        assert len(data["models"]) > 20
        groq_prov = next(p for p in data["providers"] if p["provider_id"] == "groq")
        assert groq_prov["user_has_key"] is False
        assert groq_prov["user_key_status"] == "none"

        # Sign up + login -> add active groq metadata -> GET /v1/models reflects user_has_key=True
        client.post(
            "/v1/auth/signup",
            json={
                "email": "models@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        login = client.post(
            "/v1/auth/login",
            json={
                "email": "models@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        uid = login.json()["user_id"]

        meta_source.key_metadata["aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"] = (
            KeyMetadataRecord(
                key_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                user_id=uid,
                provider_id="groq",
                masked_preview="...1234",
                fingerprint="fp_1234",
                status="active",
                created_at=datetime.now(UTC),
            )
        )

        authed = client.get("/v1/models")
        assert authed.status_code == 200
        authed_body = authed.json()
        groq_authed = next(
            p for p in authed_body["providers"] if p["provider_id"] == "groq"
        )
        assert groq_authed["user_has_key"] is True
        assert groq_authed["user_key_status"] == "active"
        groq_models = [m for m in authed_body["models"] if m["provider_id"] == "groq"]
        assert all(m["user_has_key"] is True for m in groq_models)
        assert SENTINEL not in authed.text
