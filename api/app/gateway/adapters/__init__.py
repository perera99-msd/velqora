"""Unified provider adapter exports and adapter factory."""

from __future__ import annotations

import httpx

from ..egress import EgressGuard
from ..registry import ProviderMetadata
from .anthropic import AnthropicAdapter
from .base import (
    ChatMessage,
    NormalizedChatCompletion,
    NormalizedChatRequest,
    NormalizedStreamChunk,
    ProviderAdapter,
    ProviderAuthError,
    ProviderGatewayError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
    TokenUsage,
)
from .gemini import GeminiAdapter
from .openai_compat import OpenAICompatAdapter


def get_adapter_for_provider(
    *,
    provider_id: str,
    catalog: dict[str, ProviderMetadata],
    egress: EgressGuard,
    mock_provider_url: str = "http://localhost:8090",
    transport: httpx.AsyncBaseTransport | None = None,
) -> ProviderAdapter:
    """Instantiate the appropriate ProviderAdapter from signed registry metadata."""
    meta = catalog.get(provider_id)
    adapter_kind = meta.adapter if meta is not None else "openai_compat"
    if adapter_kind == "google_genai":
        return GeminiAdapter(
            egress=egress,
            mock_provider_url=mock_provider_url,
            transport=transport,
        )
    if adapter_kind == "anthropic_messages":
        return AnthropicAdapter(
            egress=egress,
            mock_provider_url=mock_provider_url,
            transport=transport,
        )
    base_urls = {pid: item.base_url for pid, item in catalog.items()}
    return OpenAICompatAdapter(
        egress=egress,
        base_urls=base_urls,
        mock_provider_url=mock_provider_url,
        transport=transport,
    )


__all__ = [
    "AnthropicAdapter",
    "ChatMessage",
    "GeminiAdapter",
    "NormalizedChatCompletion",
    "NormalizedChatRequest",
    "NormalizedStreamChunk",
    "OpenAICompatAdapter",
    "ProviderAdapter",
    "ProviderAuthError",
    "ProviderGatewayError",
    "ProviderRateLimitError",
    "ProviderTimeoutError",
    "ProviderUpstreamError",
    "TokenUsage",
    "get_adapter_for_provider",
]
