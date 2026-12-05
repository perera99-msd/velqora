"""Unified ProviderAdapter interface, normalized schemas, and safe error taxonomy."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Literal, Protocol

import httpx

from ...core.redaction import redact_string
from ..egress import EgressGuard
from ..secrets import SecretStr


@dataclass(frozen=True)
class ChatMessage:
    """Normalized internal chat message."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str


@dataclass(frozen=True)
class NormalizedChatRequest:
    """Provider-agnostic chat request normalized before adapter translation."""

    provider_id: str
    model: str
    messages: list[ChatMessage]
    temperature: float | None = None
    max_tokens: int | None = None
    stream: bool = False
    mock_scenario: str | None = None


@dataclass(frozen=True)
class TokenUsage:
    """Normalized token usage counters."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True)
class NormalizedChatCompletion:
    """OpenAI-compatible normalized non-streaming chat completion."""

    id: str
    provider_id: str
    model: str
    content: str
    finish_reason: str | None = "stop"
    usage: TokenUsage = field(default_factory=TokenUsage)


@dataclass(frozen=True)
class NormalizedStreamChunk:
    """OpenAI-compatible normalized SSE stream delta chunk."""

    id: str
    provider_id: str
    model: str
    delta: str
    finish_reason: str | None = None
    usage: TokenUsage | None = None


class ProviderGatewayError(RuntimeError):
    """Base normalized exception for outbound provider calls (zero raw secrets)."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str,
        status_code: int | None = None,
    ) -> None:
        super().__init__(redact_string(message))
        self.provider_id = provider_id
        self.status_code = status_code


class ProviderRateLimitError(ProviderGatewayError):
    """Raised on HTTP 429 with optional parsed Retry-After header (seconds)."""

    def __init__(
        self,
        message: str,
        *,
        provider_id: str,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message, provider_id=provider_id, status_code=429)
        self.retry_after = retry_after


class ProviderAuthError(ProviderGatewayError):
    """Raised on HTTP 401/403 authentication or authorization rejection."""


class ProviderTimeoutError(ProviderGatewayError):
    """Raised on connect, read, or total timeout against an upstream provider."""


class ProviderUpstreamError(ProviderGatewayError):
    """Raised on HTTP 5xx, malformed payloads, network failure, or mid-stream drops."""


class ProviderAdapter(Protocol):
    """Protocol implemented by all normalized VELQORA provider adapters."""

    async def complete(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> NormalizedChatCompletion: ...

    def stream(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> AsyncIterator[NormalizedStreamChunk]: ...


def parse_retry_after(response: httpx.Response) -> int | None:
    """Parse integer Retry-After header if present and positive."""
    raw = response.headers.get("retry-after")
    if not raw:
        return None
    try:
        parsed = int(raw.strip())
    except ValueError:
        return None
    return max(1, parsed)


def raise_for_provider_status(
    *,
    provider_id: str,
    response: httpx.Response,
    egress: EgressGuard,
) -> None:
    """Enforce no-redirect and map upstream HTTP error codes to normalized exceptions."""
    egress.assert_not_redirect(response)
    code = response.status_code
    if 200 <= code < 300:
        return
    if code in {401, 403}:
        raise ProviderAuthError(
            f"Provider '{provider_id}' rejected authentication (HTTP {code})",
            provider_id=provider_id,
            status_code=code,
        )
    if code == 429:
        retry_after = parse_retry_after(response)
        raise ProviderRateLimitError(
            f"Provider '{provider_id}' rate limit exceeded (HTTP 429)",
            provider_id=provider_id,
            retry_after=retry_after,
        )
    raise ProviderUpstreamError(
        f"Provider '{provider_id}' returned upstream error (HTTP {code})",
        provider_id=provider_id,
        status_code=code,
    )
