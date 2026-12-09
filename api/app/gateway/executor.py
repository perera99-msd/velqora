"""Bounded Failover Executor & Mid-Stream Continuation Recovery (Trust Zone 3)."""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..telemetry import REGISTRY
from .adapters import (
    ChatMessage,
    NormalizedChatCompletion,
    NormalizedChatRequest,
    NormalizedStreamChunk,
    ProviderAdapter,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
    get_adapter_for_provider,
)
from .egress import EgressGuard, EgressViolationError
from .registry import ProviderMetadata, build_provider_terms
from .router import AutoRouter, ProviderHealthTracker, RouteCandidate, UserActiveKey
from .secrets import SecretStr

logger = logging.getLogger("velqora.gateway.executor")

CONTINUATION_SYSTEM_INSTRUCTION = (
    "Continue seamlessly from the exact point where your previous assistant message stopped. "
    "Do not repeat any words or characters already emitted."
)


def deduplicate_continuation_text(emitted_prefix: str, incoming_text: str) -> str:
    """Strip any repeated prefix or trailing suffix of emitted_prefix from incoming_text."""
    if not emitted_prefix or not incoming_text:
        return incoming_text
    if incoming_text.startswith(emitted_prefix):
        return incoming_text[len(emitted_prefix) :]

    window = min(len(emitted_prefix), len(incoming_text), 512)
    for overlap_len in range(window, 0, -1):
        suffix = emitted_prefix[-overlap_len:]
        if incoming_text.startswith(suffix):
            return incoming_text[overlap_len:]
    return incoming_text


class StreamContinuationDeduplicator:
    """Incremental SSE delta filter preventing duplicate emission of already-sent tokens."""

    def __init__(self, emitted_prefix: str, *, max_suffix_window: int = 256) -> None:
        self._prefix = emitted_prefix
        self._tail = emitted_prefix[-max_suffix_window:] if emitted_prefix else ""
        self._buffer = ""
        self._resolved = not bool(emitted_prefix)

    def _could_overlap_further(self, candidate: str) -> bool:
        if not candidate or len(candidate) >= len(self._prefix):
            return False
        if self._prefix.startswith(candidate):
            return True
        tail = self._tail
        return any(tail[idx:].startswith(candidate) for idx in range(len(tail)))

    def feed(self, delta: str) -> str:
        """Process next stream delta and emit deduplicated text ready for client SSE."""
        if self._resolved:
            return delta
        if not delta:
            return ""
        self._buffer += delta
        if self._could_overlap_further(self._buffer):
            return ""
        out = deduplicate_continuation_text(self._prefix, self._buffer)
        self._buffer = ""
        self._resolved = True
        return out

    def flush(self) -> str:
        """Flush any buffered text at stream completion or error."""
        if self._resolved or not self._buffer:
            self._buffer = ""
            self._resolved = True
            return ""
        out = deduplicate_continuation_text(self._prefix, self._buffer)
        self._buffer = ""
        self._resolved = True
        return out


@dataclass(frozen=True)
class FailoverEvent:
    """Sanitized single failover hop telemetry record (zero secrets)."""

    from_provider_id: str
    from_model_id: str
    reason: str
    status_code: int | None = None
    retry_after_seconds: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_provider_id": self.from_provider_id,
            "from_model_id": self.from_model_id,
            "reason": redact_string(self.reason),
            "status_code": self.status_code,
            "retry_after_seconds": self.retry_after_seconds,
        }


@dataclass(frozen=True)
class RouteExecutionMeta:
    """Non-sensitive routing & failover metadata emitted in velqora.meta and headers."""

    provider_id: str
    model_id: str
    tier: str
    agent_mode: str
    failover_count: int = 0
    recovered_midstream: bool = False
    paid_escalation: bool = False
    failover_events: tuple[FailoverEvent, ...] = field(default_factory=tuple)
    provider_terms: dict[str, Any] | None = None
    delegation: dict[str, Any] | None = None
    thread_id: str | None = None
    user_message_id: str | None = None
    assistant_message_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "tier": self.tier,
            "agent_mode": self.agent_mode,
            "failover_count": self.failover_count,
            "recovered_midstream": self.recovered_midstream,
            "paid_escalation": self.paid_escalation,
            "failover_events": [ev.to_dict() for ev in self.failover_events],
        }
        if self.provider_terms is not None:
            out["provider_terms"] = dict(self.provider_terms)
        if self.delegation is not None:
            out["delegation"] = dict(self.delegation)
        if self.thread_id is not None:
            out["thread_id"] = self.thread_id
        if self.user_message_id is not None:
            out["user_message_id"] = self.user_message_id
        if self.assistant_message_id is not None:
            out["assistant_message_id"] = self.assistant_message_id
        return out


@dataclass(frozen=True)
class ChatExecutionResult:
    """Completed non-streaming chat result paired with sanitized routing metadata."""

    completion: NormalizedChatCompletion
    meta: RouteExecutionMeta


class ChatExecutionExhaustedError(RuntimeError):
    """Raised when all bounded failover attempts fail pre-token with normalized safe status."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(redact_string(message))
        self.status_code = status_code
        self.code = code
        self.message = redact_string(message)
        self.retry_after_seconds = retry_after_seconds


def _build_sse_data_frame(
    *,
    completion_id: str,
    created: int,
    model_id: str,
    delta_content: str | None = None,
    finish_reason: str | None = None,
) -> str:
    delta: dict[str, Any] = {}
    if delta_content:
        delta["content"] = delta_content
    payload = {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model_id,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
            }
        ],
    }
    return f"data: {json.dumps(payload)}\n\n"


def _build_velqora_meta_frame(meta: RouteExecutionMeta) -> str:
    return f"event: velqora.meta\ndata: {json.dumps(meta.to_dict())}\n\n"


def _build_continuation_messages(
    base_messages: list[ChatMessage],
    emitted_prefix: str,
) -> list[ChatMessage]:
    return [
        *base_messages,
        ChatMessage(role="assistant", content=emitted_prefix),
        ChatMessage(role="user", content=CONTINUATION_SYSTEM_INSTRUCTION),
    ]


class ChatGatewayExecutor:
    """Executes Auto-Routed requests with bounded failover and mid-stream recovery."""

    def __init__(
        self,
        *,
        cfg: GatewaySettings,
        catalog: dict[str, ProviderMetadata],
        router: AutoRouter,
        health_tracker: ProviderHealthTracker,
        broker: BrokerClient,
        egress: EgressGuard,
        adapter_factory: Callable[..., ProviderAdapter] = get_adapter_for_provider,
        provider_transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = 3,
    ) -> None:
        self._cfg = cfg
        self._catalog = catalog
        self._router = router
        self._health = health_tracker
        self._broker = broker
        self._egress = egress
        self._adapter_factory = adapter_factory
        self._transport = provider_transport
        self._max_attempts = max(1, max_attempts)

    def _resolve_mock_scenario(
        self,
        provider_id: str,
        mock_scenarios: dict[str, str] | None,
    ) -> str | None:
        if self._cfg.app_env not in {"local", "test"} or not mock_scenarios:
            return None
        raw = mock_scenarios.get(provider_id)
        return str(raw).strip() if raw else None

    async def _unwrap_secret(
        self,
        *,
        user_id: str,
        candidate: RouteCandidate,
        request_id: str,
    ) -> SecretStr:
        data = await self._broker.unwrap_for_call(
            user_id=user_id,
            key_id=candidate.key_id,
            provider_id=candidate.provider_id,
            request_id=request_id,
        )
        raw = str(data.pop("plaintext", ""))
        data.clear()
        secret = SecretStr(raw)
        del raw
        return secret

    async def _record_use(
        self,
        *,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        request_id: str,
    ) -> None:
        try:
            await self._broker.record_use(
                user_id=user_id,
                key_id=key_id,
                mark_invalid=mark_invalid,
                request_id=request_id,
            )
        except BrokerClientError as exc:
            logger.warning(
                "Key Broker record-use audit failed code=%s status=%s",
                redact_string(exc.code),
                exc.status_code,
            )

    def _build_adapter(self, provider_id: str) -> ProviderAdapter:
        return self._adapter_factory(
            provider_id=provider_id,
            catalog=self._catalog,
            egress=self._egress,
            mock_provider_url=self._cfg.mock_provider_url,
            transport=self._transport,
        )

    async def _handle_provider_failure(
        self,
        *,
        user_id: str,
        candidate: RouteCandidate,
        exc: Exception,
        request_id: str,
        failover_events: list[FailoverEvent],
    ) -> tuple[bool, int | None]:
        """Update health tracker + Zone 4 audit on failure; return (was_rate_limit, retry_after)."""
        if isinstance(exc, ProviderRateLimitError):
            applied_cd = await self._health.record_429(
                user_id=user_id,
                provider_id=candidate.provider_id,
                retry_after=exc.retry_after,
            )
            REGISTRY.inc_provider_429(provider_id=candidate.provider_id)
            REGISTRY.inc_failover(
                from_provider=candidate.provider_id,
                reason="rate_limited",
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=False,
                request_id=request_id,
            )
            failover_events.append(
                FailoverEvent(
                    from_provider_id=candidate.provider_id,
                    from_model_id=candidate.model_id,
                    reason="rate_limited",
                    status_code=429,
                    retry_after_seconds=applied_cd,
                )
            )
            return True, applied_cd

        if isinstance(exc, ProviderAuthError):
            REGISTRY.inc_failover(
                from_provider=candidate.provider_id,
                reason="invalid_credentials",
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=True,
                request_id=request_id,
            )
            failover_events.append(
                FailoverEvent(
                    from_provider_id=candidate.provider_id,
                    from_model_id=candidate.model_id,
                    reason="invalid_credentials",
                    status_code=exc.status_code or 401,
                )
            )
            return False, None

        if isinstance(exc, ProviderTimeoutError):
            REGISTRY.inc_failover(
                from_provider=candidate.provider_id,
                reason="timeout",
            )
            await self._health.record_failure(
                user_id=user_id,
                provider_id=candidate.provider_id,
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=False,
                request_id=request_id,
            )
            failover_events.append(
                FailoverEvent(
                    from_provider_id=candidate.provider_id,
                    from_model_id=candidate.model_id,
                    reason="timeout",
                    status_code=504,
                )
            )
            return False, None

        if isinstance(exc, (ProviderUpstreamError, EgressViolationError)):
            REGISTRY.inc_failover(
                from_provider=candidate.provider_id,
                reason="upstream_error",
            )
            await self._health.record_failure(
                user_id=user_id,
                provider_id=candidate.provider_id,
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=False,
                request_id=request_id,
            )
            status_code = exc.status_code if isinstance(exc, ProviderUpstreamError) else 403
            failover_events.append(
                FailoverEvent(
                    from_provider_id=candidate.provider_id,
                    from_model_id=candidate.model_id,
                    reason="upstream_error",
                    status_code=status_code,
                )
            )
            return False, None

        await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
        failover_events.append(
            FailoverEvent(
                from_provider_id=candidate.provider_id,
                from_model_id=candidate.model_id,
                reason="broker_or_gateway_error",
                status_code=getattr(exc, "status_code", 503),
            )
        )
        return False, None

    @staticmethod
    def _raise_exhausted(
        *,
        rate_limited_count: int,
        attempt_count: int,
        min_retry_after: int | None,
    ) -> ChatExecutionExhaustedError:
        if attempt_count > 0 and rate_limited_count == attempt_count:
            return ChatExecutionExhaustedError(
                status_code=429,
                code="ALL_PROVIDERS_RATE_LIMITED",
                message="All eligible provider keys are currently rate-limited. Retry shortly.",
                retry_after_seconds=min_retry_after or 60,
            )
        return ChatExecutionExhaustedError(
            status_code=503,
            code="ALL_PROVIDERS_UNAVAILABLE",
            message="No healthy provider key could complete the request.",
        )

    def _provider_terms_for(self, provider_id: str) -> dict[str, Any] | None:
        meta = self._catalog.get(provider_id)
        if meta is None:
            return None
        return build_provider_terms(meta.privacy_and_terms, meta.rate_limits)

    def _is_paid_candidate(self, candidate: RouteCandidate) -> bool:
        meta = self._catalog.get(candidate.provider_id)
        return candidate.tier == "tier_4" or (meta is not None and meta.paid_only)

    def _is_paid_escalation(self, model: str, candidate: RouteCandidate) -> bool:
        is_auto = (model or "auto").strip().lower() == "auto"
        return is_auto and self._is_paid_candidate(candidate)

    def _bound_candidates(
        self,
        candidates: list[RouteCandidate],
        *,
        allow_paid_escalation: bool,
    ) -> list[RouteCandidate]:
        bounded = candidates[: self._max_attempts]
        if allow_paid_escalation and not any(self._is_paid_candidate(c) for c in bounded):
            for extra in candidates[self._max_attempts :]:
                if self._is_paid_candidate(extra):
                    bounded = [*bounded, extra]
                    break
        return bounded

    async def execute_completion(
        self,
        *,
        user_id: str,
        user_keys: Sequence[UserActiveKey],
        model: str,
        messages: list[ChatMessage],
        agent_mode: str = "general",
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        request_id: str,
        mock_scenarios: dict[str, str] | None = None,
        extra_required_capabilities: Sequence[str] = (),
        delegation: dict[str, Any] | None = None,
        thread_id: str | None = None,
        user_message_id: str | None = None,
        assistant_message_id: str | None = None,
    ) -> ChatExecutionResult:
        """Execute non-streaming completion with bounded real-time failover."""
        self._router.check_manual_model_compatibility(
            user_keys=user_keys,
            model=model,
            agent_mode=agent_mode,
            extra_required_capabilities=extra_required_capabilities,
            allow_paid_escalation=allow_paid_escalation,
            privacy_shield=privacy_shield,
        )
        estimated_tokens = max(1, sum(len(m.content) for m in messages) // 4)
        candidates = await self._router.select_candidates(
            user_id=user_id,
            user_keys=user_keys,
            model=model,
            agent_mode=agent_mode,
            privacy_shield=privacy_shield,
            allow_paid_escalation=allow_paid_escalation,
            estimated_prompt_tokens=estimated_tokens,
        )
        bounded = self._bound_candidates(
            candidates,
            allow_paid_escalation=allow_paid_escalation,
        )
        if not bounded:
            raise ChatExecutionExhaustedError(
                status_code=503,
                code="NO_ELIGIBLE_PROVIDERS",
                message="No healthy eligible provider keys match this request.",
            )

        failover_events: list[FailoverEvent] = []
        rate_limited_count = 0
        min_retry_after: int | None = None

        for candidate in bounded:
            api_key: SecretStr | None = None
            call_started = time.perf_counter()
            try:
                api_key = await self._unwrap_secret(
                    user_id=user_id,
                    candidate=candidate,
                    request_id=request_id,
                )
                adapter = self._build_adapter(candidate.provider_id)
                req = NormalizedChatRequest(
                    provider_id=candidate.provider_id,
                    model=candidate.model_id,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=False,
                    mock_scenario=self._resolve_mock_scenario(
                        candidate.provider_id,
                        mock_scenarios,
                    ),
                )
                completion = await adapter.complete(
                    req,
                    api_key=api_key,
                    request_id=request_id,
                )
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderTimeoutError,
                ProviderUpstreamError,
                EgressViolationError,
                BrokerClientError,
            ) as exc:
                is_rl, retry_s = await self._handle_provider_failure(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                    failover_events=failover_events,
                )
                if is_rl:
                    rate_limited_count += 1
                    if retry_s is not None and (
                        min_retry_after is None or retry_s < min_retry_after
                    ):
                        min_retry_after = retry_s
                continue
            finally:
                if api_key is not None:
                    api_key.clear()

            elapsed_s = max(0.0005, time.perf_counter() - call_started)
            out_tokens = max(
                1,
                completion.usage.completion_tokens or (len(completion.content) // 4),
            )
            REGISTRY.observe_ttft_ms(
                provider_id=candidate.provider_id,
                agent_mode=agent_mode,
                value_ms=elapsed_s * 1000.0,
            )
            REGISTRY.observe_tokens_per_sec(
                provider_id=candidate.provider_id,
                value=out_tokens / elapsed_s,
            )
            REGISTRY.inc_request(
                provider_id=candidate.provider_id,
                agent_mode=agent_mode,
            )
            await self._health.record_success(
                user_id=user_id,
                provider_id=candidate.provider_id,
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=False,
                request_id=request_id,
            )
            meta = RouteExecutionMeta(
                provider_id=candidate.provider_id,
                model_id=candidate.model_id,
                tier=candidate.tier,
                agent_mode=agent_mode,
                failover_count=len(failover_events),
                recovered_midstream=False,
                paid_escalation=self._is_paid_escalation(model, candidate),
                failover_events=tuple(failover_events),
                provider_terms=self._provider_terms_for(candidate.provider_id),
                delegation=delegation,
                thread_id=thread_id,
                user_message_id=user_message_id,
                assistant_message_id=assistant_message_id,
            )
            return ChatExecutionResult(completion=completion, meta=meta)

        raise self._raise_exhausted(
            rate_limited_count=rate_limited_count,
            attempt_count=len(bounded),
            min_retry_after=min_retry_after,
        )

    async def start_stream(
        self,
        *,
        user_id: str,
        user_keys: Sequence[UserActiveKey],
        model: str,
        messages: list[ChatMessage],
        agent_mode: str = "general",
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
        temperature: float | None = None,
        max_tokens: int | None = None,
        request_id: str,
        mock_scenarios: dict[str, str] | None = None,
        extra_required_capabilities: Sequence[str] = (),
        delegation: dict[str, Any] | None = None,
        thread_id: str | None = None,
        user_message_id: str | None = None,
        assistant_message_id: str | None = None,
        on_stream_complete: Callable[[str, RouteExecutionMeta], Awaitable[None]] | None = None,
        on_stream_interrupted: (
            Callable[[str, str, RouteExecutionMeta], Awaitable[None]] | None
        ) = None,
    ) -> tuple[RouteExecutionMeta, AsyncIterator[str]]:
        """Negotiate first streaming token pre-HTTP-200 and return recovery SSE stream."""
        self._router.check_manual_model_compatibility(
            user_keys=user_keys,
            model=model,
            agent_mode=agent_mode,
            extra_required_capabilities=extra_required_capabilities,
            allow_paid_escalation=allow_paid_escalation,
            privacy_shield=privacy_shield,
        )
        estimated_tokens = max(1, sum(len(m.content) for m in messages) // 4)
        candidates = await self._router.select_candidates(
            user_id=user_id,
            user_keys=user_keys,
            model=model,
            agent_mode=agent_mode,
            privacy_shield=privacy_shield,
            allow_paid_escalation=allow_paid_escalation,
            estimated_prompt_tokens=estimated_tokens,
        )
        bounded = self._bound_candidates(
            candidates,
            allow_paid_escalation=allow_paid_escalation,
        )
        if not bounded:
            raise ChatExecutionExhaustedError(
                status_code=503,
                code="NO_ELIGIBLE_PROVIDERS",
                message="No healthy eligible provider keys match this request.",
            )

        failover_events: list[FailoverEvent] = []
        rate_limited_count = 0
        min_retry_after: int | None = None

        active_idx = -1
        active_iter: AsyncIterator[NormalizedStreamChunk] | None = None
        active_secret: SecretStr | None = None
        first_chunk: NormalizedStreamChunk | None = None

        for idx, candidate in enumerate(bounded):
            api_key: SecretStr | None = None
            stream_iter: AsyncIterator[NormalizedStreamChunk] | None = None
            attempt_started = time.perf_counter()
            try:
                api_key = await self._unwrap_secret(
                    user_id=user_id,
                    candidate=candidate,
                    request_id=request_id,
                )
                adapter = self._build_adapter(candidate.provider_id)
                req = NormalizedChatRequest(
                    provider_id=candidate.provider_id,
                    model=candidate.model_id,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True,
                    mock_scenario=self._resolve_mock_scenario(
                        candidate.provider_id,
                        mock_scenarios,
                    ),
                )
                stream_iter = adapter.stream(req, api_key=api_key, request_id=request_id)
                first_chunk = await anext(stream_iter)
                REGISTRY.observe_ttft_ms(
                    provider_id=candidate.provider_id,
                    agent_mode=agent_mode,
                    value_ms=(time.perf_counter() - attempt_started) * 1000.0,
                )
                active_idx = idx
                active_iter = stream_iter
                active_secret = api_key
                break
            except StopAsyncIteration:
                # Empty stream counts as upstream failure pre-token
                if api_key is not None:
                    api_key.clear()
                is_rl, retry_s = await self._handle_provider_failure(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderUpstreamError(
                        f"Empty stream from provider '{candidate.provider_id}'",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    ),
                    request_id=request_id,
                    failover_events=failover_events,
                )
                if is_rl:
                    rate_limited_count += 1
                    if retry_s is not None and (
                        min_retry_after is None or retry_s < min_retry_after
                    ):
                        min_retry_after = retry_s
                continue
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderTimeoutError,
                ProviderUpstreamError,
                EgressViolationError,
                BrokerClientError,
            ) as exc:
                if api_key is not None:
                    api_key.clear()
                is_rl, retry_s = await self._handle_provider_failure(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                    failover_events=failover_events,
                )
                if is_rl:
                    rate_limited_count += 1
                    if retry_s is not None and (
                        min_retry_after is None or retry_s < min_retry_after
                    ):
                        min_retry_after = retry_s
                continue

        if active_iter is None or first_chunk is None or active_idx < 0:
            raise self._raise_exhausted(
                rate_limited_count=rate_limited_count,
                attempt_count=len(bounded),
                min_retry_after=min_retry_after,
            )

        active_candidate = bounded[active_idx]
        initial_meta = RouteExecutionMeta(
            provider_id=active_candidate.provider_id,
            model_id=active_candidate.model_id,
            tier=active_candidate.tier,
            agent_mode=agent_mode,
            failover_count=len(failover_events),
            recovered_midstream=False,
            paid_escalation=self._is_paid_escalation(model, active_candidate),
            failover_events=tuple(failover_events),
            provider_terms=self._provider_terms_for(active_candidate.provider_id),
            delegation=delegation,
            thread_id=thread_id,
            user_message_id=user_message_id,
            assistant_message_id=assistant_message_id,
        )

        async def _sse_generator() -> AsyncIterator[str]:
            REGISTRY.inc_active_streams()
            stream_gen_started = time.perf_counter()
            completion_id = first_chunk.id or f"chatcmpl-{uuid.uuid4().hex[:12]}"
            created_ts = int(time.time())
            emitted_parts: list[str] = []
            current_candidate = active_candidate
            current_iter: AsyncIterator[NormalizedStreamChunk] | None = active_iter
            current_secret: SecretStr | None = active_secret

            try:
                yield _build_velqora_meta_frame(initial_meta)

                stream_completed = False
                try:
                    if first_chunk.delta:
                        emitted_parts.append(first_chunk.delta)
                        yield _build_sse_data_frame(
                            completion_id=completion_id,
                            created=created_ts,
                            model_id=current_candidate.model_id,
                            delta_content=first_chunk.delta,
                        )

                    assert current_iter is not None
                    while True:
                        try:
                            chunk = await anext(current_iter)
                        except StopAsyncIteration:
                            gen_elapsed = max(0.0005, time.perf_counter() - stream_gen_started)
                            est_out_toks = max(1, len("".join(emitted_parts)) // 4)
                            REGISTRY.observe_tokens_per_sec(
                                provider_id=current_candidate.provider_id,
                                value=est_out_toks / gen_elapsed,
                            )
                            REGISTRY.inc_request(
                                provider_id=current_candidate.provider_id,
                                agent_mode=agent_mode,
                            )
                            await self._health.record_success(
                                user_id=user_id,
                                provider_id=current_candidate.provider_id,
                            )
                            await self._record_use(
                                user_id=user_id,
                                key_id=current_candidate.key_id,
                                mark_invalid=False,
                                request_id=request_id,
                            )
                            if on_stream_complete is not None:
                                await on_stream_complete("".join(emitted_parts), initial_meta)
                            yield _build_sse_data_frame(
                                completion_id=completion_id,
                                created=created_ts,
                                model_id=current_candidate.model_id,
                                finish_reason="stop",
                            )
                            yield "data: [DONE]\n\n"
                            stream_completed = True
                            break
                        except (
                            ProviderRateLimitError,
                            ProviderAuthError,
                            ProviderTimeoutError,
                            ProviderUpstreamError,
                            EgressViolationError,
                        ) as exc:
                            await self._handle_provider_failure(
                                user_id=user_id,
                                candidate=current_candidate,
                                exc=exc,
                                request_id=request_id,
                                failover_events=failover_events,
                            )
                            break

                        if chunk.delta:
                            emitted_parts.append(chunk.delta)
                            yield _build_sse_data_frame(
                                completion_id=completion_id,
                                created=created_ts,
                                model_id=current_candidate.model_id,
                                delta_content=chunk.delta,
                            )
                finally:
                    if current_secret is not None:
                        current_secret.clear()
                    if current_iter is not None and hasattr(current_iter, "aclose"):
                        await current_iter.aclose()  # type: ignore[attr-defined]

                if stream_completed:
                    return

                # Post-token mid-stream recovery across remaining bounded candidates
                emitted_prefix = "".join(emitted_parts)
                continuation_messages = _build_continuation_messages(messages, emitted_prefix)

                for next_candidate in bounded[active_idx + 1 :]:
                    rec_secret: SecretStr | None = None
                    rec_iter: AsyncIterator[NormalizedStreamChunk] | None = None
                    dedup = StreamContinuationDeduplicator(emitted_prefix)
                    meta_sent = False
                    try:
                        rec_secret = await self._unwrap_secret(
                            user_id=user_id,
                            candidate=next_candidate,
                            request_id=request_id,
                        )
                        adapter = self._build_adapter(next_candidate.provider_id)
                        rec_req = NormalizedChatRequest(
                            provider_id=next_candidate.provider_id,
                            model=next_candidate.model_id,
                            messages=continuation_messages,
                            temperature=temperature,
                            max_tokens=max_tokens,
                            stream=True,
                            mock_scenario=self._resolve_mock_scenario(
                                next_candidate.provider_id,
                                mock_scenarios,
                            ),
                        )
                        rec_meta = RouteExecutionMeta(
                            provider_id=next_candidate.provider_id,
                            model_id=next_candidate.model_id,
                            tier=next_candidate.tier,
                            agent_mode=agent_mode,
                            failover_count=len(failover_events),
                            recovered_midstream=True,
                            paid_escalation=self._is_paid_escalation(model, next_candidate),
                            failover_events=tuple(failover_events),
                            provider_terms=self._provider_terms_for(next_candidate.provider_id),
                            delegation=delegation,
                            thread_id=thread_id,
                            user_message_id=user_message_id,
                            assistant_message_id=assistant_message_id,
                        )
                        rec_iter = adapter.stream(
                            rec_req, api_key=rec_secret, request_id=request_id
                        )
                        async for chunk in rec_iter:
                            if not meta_sent:
                                yield _build_velqora_meta_frame(rec_meta)
                                meta_sent = True
                            if chunk.delta:
                                filtered = dedup.feed(chunk.delta)
                                if filtered:
                                    emitted_parts.append(filtered)
                                    yield _build_sse_data_frame(
                                        completion_id=completion_id,
                                        created=created_ts,
                                        model_id=next_candidate.model_id,
                                        delta_content=filtered,
                                    )
                        flushed = dedup.flush()
                        if flushed:
                            emitted_parts.append(flushed)
                            yield _build_sse_data_frame(
                                completion_id=completion_id,
                                created=created_ts,
                                model_id=next_candidate.model_id,
                                delta_content=flushed,
                            )
                        REGISTRY.inc_request(
                            provider_id=next_candidate.provider_id,
                            agent_mode=agent_mode,
                        )
                        await self._health.record_success(
                            user_id=user_id,
                            provider_id=next_candidate.provider_id,
                        )
                        await self._record_use(
                            user_id=user_id,
                            key_id=next_candidate.key_id,
                            mark_invalid=False,
                            request_id=request_id,
                        )
                        if on_stream_complete is not None:
                            await on_stream_complete("".join(emitted_parts), rec_meta)
                        yield _build_sse_data_frame(
                            completion_id=completion_id,
                            created=created_ts,
                            model_id=next_candidate.model_id,
                            finish_reason="stop",
                        )
                        yield "data: [DONE]\n\n"
                        return
                    except (
                        ProviderRateLimitError,
                        ProviderAuthError,
                        ProviderTimeoutError,
                        ProviderUpstreamError,
                        EgressViolationError,
                        BrokerClientError,
                    ) as exc:
                        emitted_prefix = "".join(emitted_parts)
                        continuation_messages = _build_continuation_messages(
                            messages, emitted_prefix
                        )
                        await self._handle_provider_failure(
                            user_id=user_id,
                            candidate=next_candidate,
                            exc=exc,
                            request_id=request_id,
                            failover_events=failover_events,
                        )
                        continue
                    finally:
                        if rec_secret is not None:
                            rec_secret.clear()
                        if rec_iter is not None and hasattr(rec_iter, "aclose"):
                            await rec_iter.aclose()  # type: ignore[attr-defined]

                last_err_code = (
                    failover_events[-1].reason.upper() if failover_events else "STREAM_INTERRUPTED"
                )
                interrupted_meta = RouteExecutionMeta(
                    provider_id=active_candidate.provider_id,
                    model_id=active_candidate.model_id,
                    tier=active_candidate.tier,
                    agent_mode=agent_mode,
                    failover_count=len(failover_events),
                    recovered_midstream=False,
                    paid_escalation=self._is_paid_escalation(model, active_candidate),
                    failover_events=tuple(failover_events),
                    provider_terms=self._provider_terms_for(active_candidate.provider_id),
                    delegation=delegation,
                    thread_id=thread_id,
                    user_message_id=user_message_id,
                    assistant_message_id=assistant_message_id,
                )
                if on_stream_interrupted is not None:
                    await on_stream_interrupted(
                        "".join(emitted_parts),
                        last_err_code,
                        interrupted_meta,
                    )

                err_payload = {
                    "error": {
                        "code": "STREAM_INTERRUPTED",
                        "provider_error_code": last_err_code,
                        "assistant_message_id": assistant_message_id,
                        "message": (
                            "Upstream stream interrupted and failover candidates were exhausted."
                        ),
                    }
                }
                yield f"event: velqora.error\ndata: {json.dumps(err_payload)}\n\n"
                yield "data: [DONE]\n\n"
            finally:
                REGISTRY.dec_active_streams()

        return initial_meta, _sse_generator()
