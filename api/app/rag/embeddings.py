"""Embedding & Rerank Bounded Failover Executor for Deep Research RAG (Trust Zone 3)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass

import httpx

from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.rag_repository import normalize_vector_768
from ..gateway.adapters.base import (
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
    raise_for_provider_status,
)
from ..gateway.egress import EgressGuard, EgressViolationError
from ..gateway.executor import ChatExecutionExhaustedError, FailoverEvent
from ..gateway.registry import ProviderMetadata
from ..gateway.router import ProviderHealthTracker, RouteCandidate, UserActiveKey
from ..gateway.secrets import SecretStr

logger = logging.getLogger("velqora.rag.embeddings")

EMBEDDING_PROVIDER_PRIORITY: tuple[tuple[str, str], ...] = (
    ("google-ai-studio", "gemini-embedding-001"),
    ("jina-ai", "jina-embeddings-v5"),
    ("cohere-trial", "embed-v4.0"),
)

RERANK_PROVIDER_PRIORITY: tuple[tuple[str, str], ...] = (
    ("jina-ai", "jina-reranker-v2"),
    ("cohere-trial", "rerank-v3.5"),
)


@dataclass(frozen=True)
class EmbeddingBatchResult:
    """Normalized 768-dim embedding vectors paired with provider telemetry."""

    vectors: list[list[float]]
    provider_id: str
    model_id: str
    failover_events: tuple[FailoverEvent, ...] = ()


@dataclass(frozen=True)
class RerankResult:
    """Reranked document indices paired with provider telemetry."""

    ordered_indices: list[tuple[int, float]]
    provider_id: str | None
    model_id: str | None
    failover_events: tuple[FailoverEvent, ...] = ()


class EmbeddingAndRerankExecutor:
    """Executes `Gemini Embed -> Jina v5 -> Cohere Embed` & optional rerank failover."""

    def __init__(
        self,
        *,
        cfg: GatewaySettings,
        catalog: dict[str, ProviderMetadata],
        health_tracker: ProviderHealthTracker,
        broker: BrokerClient,
        egress: EgressGuard,
        provider_transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = 3,
    ) -> None:
        self._cfg = cfg
        self._catalog = catalog
        self._health = health_tracker
        self._broker = broker
        self._egress = egress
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

    def _build_url(self, provider_id: str, suffix: str) -> str:
        clean = suffix.lstrip("/")
        if self._egress.is_local_or_test:
            return f"{self._cfg.mock_provider_url.rstrip('/')}/v1/{clean}"
        pmeta = self._catalog.get(provider_id)
        if pmeta is None:
            raise EgressViolationError(f"Unknown provider_id '{provider_id}' in catalog")
        return f"{pmeta.base_url.rstrip('/')}/{clean}"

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
                "RAG Key Broker record-use failed code=%s status=%s",
                redact_string(exc.code),
                exc.status_code,
            )

    async def _select_candidates(
        self,
        *,
        user_id: str,
        priority: Sequence[tuple[str, str]],
        active_keys: Sequence[UserActiveKey],
        privacy_shield: bool,
    ) -> list[RouteCandidate]:
        key_by_provider: dict[str, UserActiveKey] = {}
        for k in active_keys:
            if k.status == "active" and k.provider_id not in key_by_provider:
                key_by_provider[k.provider_id] = k

        healthy: list[RouteCandidate] = []
        cooling: list[RouteCandidate] = []
        for idx, (pid, mid) in enumerate(priority):
            user_key = key_by_provider.get(pid)
            pmeta = self._catalog.get(pid)
            if user_key is None or pmeta is None:
                continue
            zero_train = bool(pmeta.privacy_and_terms.get("zero_training_eligible", False))
            if privacy_shield and not zero_train:
                continue
            cand = RouteCandidate(
                provider_id=pid,
                model_id=mid,
                key_id=user_key.key_id,
                tier=pmeta.tier,
                adapter=pmeta.adapter,
                zero_training_eligible=zero_train,
                score=round(max(0.1, 1.0 - idx * 0.1), 3),
                reason="rag_priority",
            )
            if await self._health.is_available(user_id=user_id, provider_id=pid):
                healthy.append(cand)
            else:
                cooling.append(cand)
        return [*healthy, *cooling]

    async def _handle_error(
        self,
        *,
        user_id: str,
        candidate: RouteCandidate,
        exc: Exception,
        request_id: str,
    ) -> FailoverEvent:
        if isinstance(exc, ProviderRateLimitError):
            ttl = await self._health.record_429(
                user_id=user_id,
                provider_id=candidate.provider_id,
                retry_after=exc.retry_after,
            )
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=False,
                request_id=request_id,
            )
            return FailoverEvent(
                from_provider_id=candidate.provider_id,
                from_model_id=candidate.model_id,
                reason="rate_limited",
                status_code=429,
                retry_after_seconds=ttl,
            )

        if isinstance(exc, ProviderAuthError):
            await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
            await self._record_use(
                user_id=user_id,
                key_id=candidate.key_id,
                mark_invalid=True,
                request_id=request_id,
            )
            return FailoverEvent(
                from_provider_id=candidate.provider_id,
                from_model_id=candidate.model_id,
                reason="invalid_key",
                status_code=exc.status_code,
            )

        await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
        await self._record_use(
            user_id=user_id,
            key_id=candidate.key_id,
            mark_invalid=False,
            request_id=request_id,
        )
        reason = "timeout" if isinstance(exc, ProviderTimeoutError) else "upstream_error"
        status_code = exc.status_code if isinstance(exc, ProviderUpstreamError) else 504
        return FailoverEvent(
            from_provider_id=candidate.provider_id,
            from_model_id=candidate.model_id,
            reason=reason,
            status_code=status_code,
        )

    async def embed_texts(
        self,
        *,
        user_id: str,
        texts: Sequence[str],
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        privacy_shield: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> EmbeddingBatchResult:
        """Embed texts via `Gemini Embed -> Jina v5 -> Cohere Embed` with 768-dim normalization."""
        if not texts:
            return EmbeddingBatchResult(
                vectors=[],
                provider_id="none",
                model_id="none",
            )
        candidates = await self._select_candidates(
            user_id=user_id,
            priority=EMBEDDING_PROVIDER_PRIORITY,
            active_keys=active_keys,
            privacy_shield=privacy_shield,
        )
        if not candidates:
            raise ChatExecutionExhaustedError(
                status_code=422,
                code="NO_EMBEDDING_KEY",
                message=(
                    "No active embedding provider key configured (Google AI Studio, Jina AI, "
                    "or Cohere). Connect an embedding-capable key in Key Management."
                ),
            )

        failovers: list[FailoverEvent] = []
        for candidate in candidates[: self._max_attempts]:
            url = self._build_url(candidate.provider_id, "embeddings")
            target = self._egress.validate_outbound_url(provider_id=candidate.provider_id, url=url)
            secret = await self._unwrap_secret(
                user_id=user_id,
                candidate=candidate,
                request_id=request_id,
            )
            headers: dict[str, str] = {}
            try:
                headers = {
                    "Authorization": f"Bearer {secret.get_secret_value()}",
                    "X-Request-Id": request_id,
                    "Accept": "application/json",
                }
                scenario = self._resolve_mock_scenario(candidate.provider_id, mock_scenarios)
                if scenario:
                    headers["X-Mock-Scenario"] = scenario

                payload = {"model": candidate.model_id, "input": list(texts)}
                async with self._egress.build_client(transport=self._transport) as client:
                    resp = await client.post(target.url, json=payload, headers=headers)
                raise_for_provider_status(
                    provider_id=candidate.provider_id,
                    response=resp,
                    egress=self._egress,
                )

                body = resp.json()
                data_items = body.get("data") or []
                if len(data_items) != len(texts):
                    raise ProviderUpstreamError(
                        "Embedding provider returned mismatched vector count",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    )
                ordered = sorted(data_items, key=lambda item: int(item.get("index", 0)))
                vectors = [normalize_vector_768(item["embedding"]) for item in ordered]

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
                return EmbeddingBatchResult(
                    vectors=vectors,
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    failover_events=tuple(failovers),
                )
            except httpx.TimeoutException:
                ev = await self._handle_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderTimeoutError(
                        f"Embedding provider '{candidate.provider_id}' timed out",
                        provider_id=candidate.provider_id,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            except (
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderUpstreamError,
                ProviderTimeoutError,
            ) as exc:
                ev = await self._handle_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                )
                failovers.append(ev)
            except EgressViolationError:
                raise
            except httpx.HTTPError:
                ev = await self._handle_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=ProviderUpstreamError(
                        "Embedding transport error",
                        provider_id=candidate.provider_id,
                        status_code=502,
                    ),
                    request_id=request_id,
                )
                failovers.append(ev)
            finally:
                headers.clear()
                secret.clear()

        raise ChatExecutionExhaustedError(
            status_code=429 if all(e.reason == "rate_limited" for e in failovers) else 502,
            code="EMBEDDING_PROVIDERS_FAILED",
            message="All configured embedding providers failed to embed document chunks.",
        )

    async def rerank_documents(
        self,
        *,
        user_id: str,
        query: str,
        documents: Sequence[str],
        top_n: int,
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        privacy_shield: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> RerankResult:
        """Optionally rerank candidate chunks via `Jina Reranker v2 -> Cohere Rerank v3.5`."""
        if not documents:
            return RerankResult(ordered_indices=[], provider_id=None, model_id=None)

        candidates = await self._select_candidates(
            user_id=user_id,
            priority=RERANK_PROVIDER_PRIORITY,
            active_keys=active_keys,
            privacy_shield=privacy_shield,
        )
        if not candidates:
            return RerankResult(
                ordered_indices=[(i, 0.0) for i in range(min(top_n, len(documents)))],
                provider_id=None,
                model_id=None,
            )

        failovers: list[FailoverEvent] = []
        for candidate in candidates[: self._max_attempts]:
            url = self._build_url(candidate.provider_id, "rerank")
            target = self._egress.validate_outbound_url(provider_id=candidate.provider_id, url=url)
            secret = await self._unwrap_secret(
                user_id=user_id,
                candidate=candidate,
                request_id=request_id,
            )
            headers: dict[str, str] = {}
            try:
                headers = {
                    "Authorization": f"Bearer {secret.get_secret_value()}",
                    "X-Request-Id": request_id,
                    "Accept": "application/json",
                }
                scenario = self._resolve_mock_scenario(candidate.provider_id, mock_scenarios)
                if scenario:
                    headers["X-Mock-Scenario"] = scenario

                payload = {
                    "model": candidate.model_id,
                    "query": query,
                    "documents": list(documents),
                    "top_n": min(top_n, len(documents)),
                }
                async with self._egress.build_client(transport=self._transport) as client:
                    resp = await client.post(target.url, json=payload, headers=headers)
                raise_for_provider_status(
                    provider_id=candidate.provider_id,
                    response=resp,
                    egress=self._egress,
                )

                results = resp.json().get("results") or []
                ordered = [
                    (int(r["index"]), round(float(r.get("relevance_score", 0.0)), 4))
                    for r in results
                    if 0 <= int(r.get("index", -1)) < len(documents)
                ]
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
                return RerankResult(
                    ordered_indices=ordered,
                    provider_id=candidate.provider_id,
                    model_id=candidate.model_id,
                    failover_events=tuple(failovers),
                )
            except (
                httpx.HTTPError,
                ProviderRateLimitError,
                ProviderAuthError,
                ProviderUpstreamError,
                ProviderTimeoutError,
            ) as exc:
                ev = await self._handle_error(
                    user_id=user_id,
                    candidate=candidate,
                    exc=exc,
                    request_id=request_id,
                )
                failovers.append(ev)
            except EgressViolationError:
                raise
            finally:
                headers.clear()
                secret.clear()

        # Graceful fallback to vector similarity order if optional reranker fails
        return RerankResult(
            ordered_indices=[(i, 0.0) for i in range(min(top_n, len(documents)))],
            provider_id=None,
            model_id=None,
            failover_events=tuple(failovers),
        )
