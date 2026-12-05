"""OpenAI-Compatible provider adapter (Groq, OpenRouter, OpenAI, Z.ai, NIM, DeepSeek, etc.)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from ..egress import EgressGuard, EgressViolationError
from ..secrets import SecretStr
from .base import (
    NormalizedChatCompletion,
    NormalizedChatRequest,
    NormalizedStreamChunk,
    ProviderTimeoutError,
    ProviderUpstreamError,
    TokenUsage,
    raise_for_provider_status,
)


class OpenAICompatAdapter:
    """Adapter for OpenAI Chat Completions wire-format providers + SSE error frames."""

    def __init__(
        self,
        *,
        egress: EgressGuard,
        base_urls: dict[str, str],
        mock_provider_url: str = "http://localhost:8090",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._egress = egress
        self._base_urls = {k: v.rstrip("/") for k, v in base_urls.items()}
        self._mock_url = mock_provider_url.rstrip("/")
        self._transport = transport

    def _build_url(self, provider_id: str) -> str:
        if self._egress.is_local_or_test:
            return f"{self._mock_url}/v1/chat/completions"
        base = self._base_urls.get(provider_id)
        if not base:
            raise EgressViolationError(f"Unknown provider_id '{provider_id}' for OpenAI adapter")
        return f"{base}/chat/completions"

    @staticmethod
    def _build_payload(request: NormalizedChatRequest, *, stream: bool) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": stream,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        return payload

    async def complete(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> NormalizedChatCompletion:
        url = self._build_url(request.provider_id)
        target = self._egress.validate_outbound_url(provider_id=request.provider_id, url=url)

        headers: dict[str, str] = {}
        try:
            headers = {
                "Authorization": f"Bearer {api_key.get_secret_value()}",
                "X-Request-Id": request_id,
                "Accept": "application/json",
            }
            if request.mock_scenario:
                headers["X-Mock-Scenario"] = request.mock_scenario

            async with self._egress.build_client(transport=self._transport) as client:
                resp = await client.post(
                    target.url,
                    json=self._build_payload(request, stream=False),
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Provider '{request.provider_id}' timed out",
                provider_id=request.provider_id,
            ) from exc
        except EgressViolationError:
            raise
        except httpx.HTTPError as exc:
            raise ProviderUpstreamError(
                f"Network error calling provider '{request.provider_id}'",
                provider_id=request.provider_id,
            ) from exc
        finally:
            headers.clear()

        raise_for_provider_status(
            provider_id=request.provider_id,
            response=resp,
            egress=self._egress,
        )

        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderUpstreamError(
                f"Malformed JSON from provider '{request.provider_id}'",
                provider_id=request.provider_id,
                status_code=resp.status_code,
            ) from exc

        if isinstance(data, dict) and "error" in data:
            raise ProviderUpstreamError(
                f"Upstream error payload from provider '{request.provider_id}'",
                provider_id=request.provider_id,
                status_code=resp.status_code,
            )

        choices = data.get("choices") or []
        first = choices[0] if choices else {}
        message = first.get("message") or {}
        usage_raw = data.get("usage") or {}
        return NormalizedChatCompletion(
            id=str(data.get("id", "")),
            provider_id=request.provider_id,
            model=str(data.get("model", request.model)),
            content=str(message.get("content", "")),
            finish_reason=first.get("finish_reason"),
            usage=TokenUsage(
                prompt_tokens=int(usage_raw.get("prompt_tokens", 0) or 0),
                completion_tokens=int(usage_raw.get("completion_tokens", 0) or 0),
                total_tokens=int(usage_raw.get("total_tokens", 0) or 0),
            ),
        )

    async def stream(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> AsyncIterator[NormalizedStreamChunk]:
        url = self._build_url(request.provider_id)
        target = self._egress.validate_outbound_url(provider_id=request.provider_id, url=url)

        headers: dict[str, str] = {}
        try:
            headers = {
                "Authorization": f"Bearer {api_key.get_secret_value()}",
                "X-Request-Id": request_id,
                "Accept": "text/event-stream",
            }
            if request.mock_scenario:
                headers["X-Mock-Scenario"] = request.mock_scenario

            async with self._egress.build_client(transport=self._transport) as client:
                async with client.stream(
                    "POST",
                    target.url,
                    json=self._build_payload(request, stream=True),
                    headers=headers,
                ) as resp:
                    raise_for_provider_status(
                        provider_id=request.provider_id,
                        response=resp,
                        egress=self._egress,
                    )
                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        if not line or not line.startswith("data:"):
                            continue
                        data_str = line.removeprefix("data:").strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            event = json.loads(data_str)
                        except ValueError as exc:
                            raise ProviderUpstreamError(
                                f"Malformed SSE chunk from '{request.provider_id}'",
                                provider_id=request.provider_id,
                            ) from exc
                        if isinstance(event, dict) and "error" in event:
                            raise ProviderUpstreamError(
                                f"Mid-stream provider error from '{request.provider_id}'",
                                provider_id=request.provider_id,
                            )
                        choices = event.get("choices") or []
                        first = choices[0] if choices else {}
                        delta_obj = first.get("delta") or {}
                        delta_text = str(delta_obj.get("content") or "")
                        finish = first.get("finish_reason")
                        if delta_text or finish is not None:
                            yield NormalizedStreamChunk(
                                id=str(event.get("id", "")),
                                provider_id=request.provider_id,
                                model=str(event.get("model", request.model)),
                                delta=delta_text,
                                finish_reason=finish,
                            )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Provider '{request.provider_id}' stream timed out",
                provider_id=request.provider_id,
            ) from exc
        except EgressViolationError:
            raise
        except httpx.HTTPError as exc:
            raise ProviderUpstreamError(
                f"Stream connection failed for provider '{request.provider_id}'",
                provider_id=request.provider_id,
            ) from exc
        finally:
            headers.clear()
