"""Google Gemini adapter translating normalized messages to generateContent / SSE streams."""

from __future__ import annotations

import json
import uuid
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

_FINISH_MAP = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
}


class GeminiAdapter:
    """Adapter for Google AI Studio / Gemini generateContent and streamGenerateContent APIs."""

    PROD_HOST_URL = "https://generativelanguage.googleapis.com"

    def __init__(
        self,
        *,
        egress: EgressGuard,
        mock_provider_url: str = "http://localhost:8090",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._egress = egress
        self._mock_url = mock_provider_url.rstrip("/")
        self._transport = transport

    def _build_url(self, *, model: str, stream: bool) -> str:
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        base = self._mock_url if self._egress.is_local_or_test else self.PROD_HOST_URL
        return f"{base}/v1beta/models/{model}:{method}"

    @staticmethod
    def _build_payload(request: NormalizedChatRequest) -> dict[str, Any]:
        system_parts: list[dict[str, str]] = []
        contents: list[dict[str, Any]] = []
        for msg in request.messages:
            if msg.role == "system":
                system_parts.append({"text": msg.content})
            else:
                role = "model" if msg.role == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": msg.content}]})

        payload: dict[str, Any] = {"contents": contents}
        if system_parts:
            payload["systemInstruction"] = {"parts": system_parts}

        gen_cfg: dict[str, Any] = {}
        if request.temperature is not None:
            gen_cfg["temperature"] = request.temperature
        if request.max_tokens is not None:
            gen_cfg["maxOutputTokens"] = request.max_tokens
        if gen_cfg:
            payload["generationConfig"] = gen_cfg
        return payload

    @staticmethod
    def _extract_text_and_finish(candidate: dict[str, Any]) -> tuple[str, str | None]:
        content = candidate.get("content") or {}
        parts = content.get("parts") or []
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
        raw_finish = candidate.get("finishReason")
        finish = _FINISH_MAP.get(str(raw_finish), str(raw_finish).lower()) if raw_finish else None
        return text, finish

    async def complete(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> NormalizedChatCompletion:
        url = self._build_url(model=request.model, stream=False)
        target = self._egress.validate_outbound_url(provider_id=request.provider_id, url=url)

        headers: dict[str, str] = {}
        try:
            # Transmit Google API key strictly via header, NEVER in URL query parameters
            headers = {
                "x-goog-api-key": api_key.get_secret_value(),
                "X-Request-Id": request_id,
                "Accept": "application/json",
            }
            if request.mock_scenario:
                headers["X-Mock-Scenario"] = request.mock_scenario

            async with self._egress.build_client(transport=self._transport) as client:
                resp = await client.post(
                    target.url,
                    json=self._build_payload(request),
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

        candidates = data.get("candidates") or []
        first = candidates[0] if candidates else {}
        text, finish = self._extract_text_and_finish(first)
        usage_raw = data.get("usageMetadata") or {}
        return NormalizedChatCompletion(
            id=f"gem-{uuid.uuid4().hex[:12]}",
            provider_id=request.provider_id,
            model=request.model,
            content=text,
            finish_reason=finish,
            usage=TokenUsage(
                prompt_tokens=int(usage_raw.get("promptTokenCount", 0) or 0),
                completion_tokens=int(usage_raw.get("candidatesTokenCount", 0) or 0),
                total_tokens=int(usage_raw.get("totalTokenCount", 0) or 0),
            ),
        )

    async def stream(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> AsyncIterator[NormalizedStreamChunk]:
        url = self._build_url(model=request.model, stream=True)
        target = self._egress.validate_outbound_url(provider_id=request.provider_id, url=url)
        stream_id = f"gem-{uuid.uuid4().hex[:12]}"

        headers: dict[str, str] = {}
        try:
            headers = {
                "x-goog-api-key": api_key.get_secret_value(),
                "X-Request-Id": request_id,
                "Accept": "text/event-stream",
            }
            if request.mock_scenario:
                headers["X-Mock-Scenario"] = request.mock_scenario

            async with self._egress.build_client(transport=self._transport) as client:
                async with client.stream(
                    "POST",
                    target.url,
                    json=self._build_payload(request),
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
                                f"Mid-stream error from '{request.provider_id}'",
                                provider_id=request.provider_id,
                            )
                        candidates = event.get("candidates") or []
                        first = candidates[0] if candidates else {}
                        delta_text, finish = self._extract_text_and_finish(first)
                        usage_raw = event.get("usageMetadata")
                        usage = (
                            TokenUsage(
                                prompt_tokens=int(usage_raw.get("promptTokenCount", 0) or 0),
                                completion_tokens=int(
                                    usage_raw.get("candidatesTokenCount", 0) or 0
                                ),
                                total_tokens=int(usage_raw.get("totalTokenCount", 0) or 0),
                            )
                            if isinstance(usage_raw, dict)
                            else None
                        )
                        if delta_text or finish is not None:
                            yield NormalizedStreamChunk(
                                id=stream_id,
                                provider_id=request.provider_id,
                                model=request.model,
                                delta=delta_text,
                                finish_reason=finish,
                                usage=usage,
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
