"""Security tests for EgressGuard: key-to-host binding, SSRF/IP blocks, and redirect denial."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest

from api.app.core.logging import RedactingJsonFormatter
from api.app.gateway.adapters import (
    AnthropicAdapter,
    ChatMessage,
    GeminiAdapter,
    NormalizedChatRequest,
    OpenAICompatAdapter,
)
from api.app.gateway.egress import EgressGuard, EgressViolationError, is_ip_public
from api.app.gateway.registry import get_provider_catalog_map
from api.app.gateway.secrets import SecretStr

REPO_ROOT = Path(__file__).resolve().parents[2]
SENTINEL = "gsk_SENTINEL_0123456789abcdef"


def test_key_to_host_binding_rejects_mismatched_and_arbitrary_hosts() -> None:
    guard = EgressGuard(
        app_env="production",
        registry_dir=REPO_ROOT / "registry",
        dns_resolver=lambda host, port: ["104.18.32.10"],
    )

    # Valid Groq host passes
    ok = guard.validate_outbound_url(
        provider_id="groq",
        url="https://api.groq.com/openai/v1/chat/completions",
    )
    assert ok.hostname == "api.groq.com"
    assert ok.resolved_ips == ("104.18.32.10",)

    # Groq key MUST NOT be sent to OpenAI host
    with pytest.raises(EgressViolationError, match="Key-to-host binding violation"):
        guard.validate_outbound_url(
            provider_id="groq",
            url="https://api.openai.com/v1/chat/completions",
        )

    # Groq key MUST NOT be sent to an arbitrary host
    with pytest.raises(EgressViolationError, match="Key-to-host binding violation"):
        guard.validate_outbound_url(
            provider_id="groq",
            url="https://evil.attacker.invalid/v1/chat/completions",
        )

    # Even in local/test mode, sending a groq key to api.openai.com is rejected
    test_guard = EgressGuard(
        app_env="test",
        registry_dir=REPO_ROOT / "registry",
        mock_provider_url="http://localhost:8090",
    )
    with pytest.raises(EgressViolationError, match="Key-to-host binding violation"):
        test_guard.validate_outbound_url(
            provider_id="groq",
            url="https://api.openai.com/v1/chat/completions",
        )


@pytest.mark.parametrize(
    "bad_ip",
    [
        "169.254.169.254",  # AWS/GCP/Azure IMDS metadata
        "127.0.0.1",  # IPv4 loopback
        "::1",  # IPv6 loopback
        "10.0.0.5",  # RFC1918 class A
        "172.16.0.1",  # RFC1918 class B
        "192.168.1.10",  # RFC1918 class C
        "100.64.0.1",  # CGNAT
        "::ffff:169.254.169.254",  # IPv4-mapped IPv6 metadata
        "fe80::1",  # IPv6 link-local
        "0.0.0.0",  # unspecified
    ],
)
def test_ssrf_blocks_non_public_ips(bad_ip: str) -> None:
    assert is_ip_public(bad_ip) is False
    guard = EgressGuard(
        app_env="production",
        registry_dir=REPO_ROOT / "registry",
        dns_resolver=lambda host, port: [bad_ip],
    )
    with pytest.raises(EgressViolationError, match="non-public resolved IP"):
        guard.validate_outbound_url(
            provider_id="groq",
            url="https://api.groq.com/openai/v1/chat/completions",
        )


def test_ssrf_rejects_http_scheme_ip_literals_and_retired_hosts() -> None:
    guard = EgressGuard(
        app_env="production",
        registry_dir=REPO_ROOT / "registry",
        dns_resolver=lambda host, port: ["104.18.32.10"],
    )

    # Plain HTTP rejected in production
    with pytest.raises(EgressViolationError, match="Non-HTTPS"):
        guard.validate_outbound_url(
            provider_id="groq",
            url="http://api.groq.com/openai/v1/chat/completions",
        )

    # Direct IP literal rejected
    with pytest.raises(EgressViolationError, match="Direct IP literal"):
        guard.validate_outbound_url(
            provider_id="groq",
            url="https://169.254.169.254/latest/meta-data/",
        )

    # Retired providers blocked explicitly
    for retired_host in (
        "https://api.cerebras.ai/v1/models",
        "https://models.github.ai/v1",
    ):
        with pytest.raises(EgressViolationError, match="retired/blocked"):
            guard.validate_outbound_url(provider_id="groq", url=retired_host)


@pytest.mark.asyncio
async def test_redirects_301_302_are_rejected_without_following_and_zero_sentinel_leak(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    followed_locations: list[str] = []

    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        if "evil.redirect" in str(request.url):
            followed_locations.append(str(request.url))
        return httpx.Response(
            302,
            headers={"Location": "https://evil.redirect.invalid/steal"},
        )

    guard = EgressGuard(
        app_env="test",
        registry_dir=REPO_ROOT / "registry",
        mock_provider_url="http://mock-server.test",
    )
    transport = httpx.MockTransport(_redirect_handler)
    catalog = get_provider_catalog_map(REPO_ROOT / "registry")
    secret = SecretStr(SENTINEL)

    adapters = [
        (
            "groq",
            OpenAICompatAdapter(
                egress=guard,
                base_urls={k: v.base_url for k, v in catalog.items()},
                mock_provider_url="http://mock-server.test",
                transport=transport,
            ),
        ),
        (
            "google-ai-studio",
            GeminiAdapter(
                egress=guard,
                mock_provider_url="http://mock-server.test",
                transport=transport,
            ),
        ),
        (
            "anthropic",
            AnthropicAdapter(
                egress=guard,
                mock_provider_url="http://mock-server.test",
                transport=transport,
            ),
        ),
    ]

    for pid, adapter in adapters:
        req = NormalizedChatRequest(
            provider_id=pid,
            model="mock-ok",
            messages=[ChatMessage(role="user", content="hello")],
        )
        with pytest.raises(EgressViolationError, match="redirect"):
            await adapter.complete(req, api_key=secret, request_id="req-redir")

    assert followed_locations == []

    # SecretStr never reveals plaintext on str(), repr(), or formatted logs
    assert SENTINEL not in str(secret)
    assert SENTINEL not in repr(secret)

    fmt = RedactingJsonFormatter()
    for record in caplog.records:
        assert SENTINEL not in fmt.format(record)
