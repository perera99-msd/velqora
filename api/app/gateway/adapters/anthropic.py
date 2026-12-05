"""Anthropic Messages adapter translating normalized messages and SSE events."""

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

_STOP_MAP = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
}


class AnthropicAdapter:
    """Adapter for Anthropic /v1/messages (Claude) non-streaming and SSE streams."""

    PROD_BASE_URL = "https://api.anthropic.com"
    ANTHROPIC_VERSION = "2023-06-01"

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

    def _build_url(self) -> str:
        base = self._mock_url if self._egress.is_local_or_test else self.PROD_BASE_URL
        return f"{base}/v1/messages"

    @staticmethod
    def _build_payload(request: NormalizedChatRequest, *, stream: bool) -> dict[str, Any]:
        system_blocks: list[str] = []
        messages: list[dict[str, str]] = []
        for msg in request.messages:
            if msg.role == "system":
                system_blocks.append(msg.content)
            else:
                role = "assistant" if msg.role == "assistant" else "user"
                messages.append({"role": role, "content": msg.content})

        payload: dict[str, Any] = {
            "model": request.model,
            "messages": messages,
            "max_tokens": request.max_tokens or 1024,
            "stream": stream,
        }
        if system_blocks:
            payload["system"] = "\n\n".join(system_blocks)
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        return payload

    async def complete(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> NormalizedChatCompletion:
        url = self._build_url()
        target = self._egress.validate_outbound_url(provider_id=request.provider_id, url=url)

        headers: dict[str, str] = {}
        try:
            headers = {
                "x-api-key": api_key.get_secret_value(),
                "anthropic-version": self.ANTHROPIC_VERSION,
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

        blocks = data.get("content") or []
        text = "".join(
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        )
        raw_stop = data.get("stop_reason")
        finish = _STOP_MAP.get(str(raw_stop), str(raw_stop)) if raw_stop else None
        usage_raw = data.get("usage") or {}
        prompt_toks = int(usage_raw.get("input_tokens", 0) or 0)
        comp_toks = int(usage_raw.get("output_tokens", 0) or 0)
        return NormalizedChatCompletion(
            id=str(data.get("id", f"msg_{uuid.uuid4().hex[:12]}")),
            provider_id=request.provider_id,
            model=str(data.get("model", request.model)),
            content=text,
            finish_reason=finish,
            usage=TokenUsage(
                prompt_tokens=prompt_toks,
                completion_tokens=comp_toks,
                total_tokens=prompt_toks + comp_toks,
            ),
        )

    async def stream(
        self,
        request: NormalizedChatRequest,
        *,
        api_key: SecretStr,
        request_id: str,
    ) -> AsyncIterator[NormalizedStreamChunk]:
        url = self._build_url()
        target = self._egress.validate_outbound_url(provider_id=request.provider_id, url=url)
        stream_id = f"msg_{uuid.uuid4().hex[:12]}"
        input_tokens = 0

        headers: dict[str, str] = {}
        try:
            headers = {
                "x-api-key": api_key.get_secret_value(),
                "anthropic-version": self.ANTHROPIC_VERSION,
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
                        try:
                            event = json.loads(data_str)
                        except ValueError as exc:
                            raise ProviderUpstreamError(
                                f"Malformed SSE chunk from '{request.provider_id}'",
                                provider_id=request.provider_id,
                            ) from exc

                        ev_type = event.get("type")
                        if ev_type == "error" or "error" in event:
                            raise ProviderUpstreamError(
                                f"Mid-stream error from '{request.provider_id}'",
                                provider_id=request.provider_id,
                            )
                        if ev_type == "message_start":
                            msg = event.get("message") or {}
                            if msg.get("id"):
                                stream_id = str(msg["id"])
                            input_tokens = int((msg.get("usage") or {}).get("input_tokens", 0) or 0)
                        elif ev_type == "content_block_delta":
                            delta_obj = event.get("delta") or {}
                            text_piece = str(delta_obj.get("text") or "")
                            if text_piece:
                                yield NormalizedStreamChunk(
                                    id=stream_id,
                                    provider_id=request.provider_id,
                                    model=request.model,
                                    delta=text_piece,
                                    finish_reason=None,
                                )
                        elif ev_type == "message_delta":
                            delta_obj = event.get("delta") or {}
                            raw_stop = delta_obj.get("stop_reason")
                            finish = _STOP_MAP.get(str(raw_stop), "stop") if raw_stop else "stop"
                            out_toks = int((event.get("usage") or {}).get("output_tokens", 0) or 0)
                            yield NormalizedStreamChunk(
                                id=stream_id,
                                provider_id=request.provider_id,
                                model=request.model,
                                delta="",
                                finish_reason=finish,
                                usage=TokenUsage(
                                    prompt_tokens=input_tokens,
                                    completion_tokens=out_toks,
                                    total_tokens=input_tokens + out_toks,
                                ),
                            )
                        elif ev_type == "message_stop":
                            break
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
