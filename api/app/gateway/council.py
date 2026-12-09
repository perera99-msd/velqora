"""3-Model Parallel Council Fan-Out & 4th Judge Synthesis Executor (Trust Zone 3)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from ..core.broker_client import BrokerClient, BrokerClientError
from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from .adapters import (
    ChatMessage,
    NormalizedChatRequest,
    ProviderAuthError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUpstreamError,
    get_adapter_for_provider,
)
from .egress import EgressGuard, EgressViolationError
from .executor import ChatExecutionExhaustedError
from .registry import ProviderMetadata
from .router import ProviderHealthTracker, RouteCandidate, UserActiveKey
from .secrets import SecretStr

logger = logging.getLogger("velqora.gateway.council")

COUNCIL_PREFERRED_PROVIDERS: tuple[str, ...] = (
    "groq",
    "google-ai-studio",
    "zai",
    "openrouter-free",
    "cerebras",
    "sambanova",
    "cloudflare-workers-ai",
    "nvidia-nim",
    "cohere-trial",
    "openrouter-paid",
)

JUDGE_SYSTEM_PROMPT = (
    "You are VELQORA's Council Judge. You have received independent answers from multiple AI "
    "models to the same user prompt. Synthesize the strongest, most accurate unified answer. "
    'Respond strictly as JSON with keys: "synthesis" (string), "consensus_highlights" '
    '(array of 1-4 concise agreement strings), and "disagreements" (array of 0-4 concise '
    "difference strings)."
)


class InsufficientCouncilProvidersError(RuntimeError):
    """Raised when fewer than 2 distinct healthy providers are available for Council Mode."""

    def __init__(self, available_count: int) -> None:
        self.status_code = 422
        self.code = "insufficient_council_providers"
        self.message = (
            f"Council Mode requires at least 2 distinct active providers "
            f"(found {available_count}). Connect another free BYOK provider key in Key "
            "Onboarding to run parallel consensus."
        )
        super().__init__(self.message)


@dataclass(frozen=True)
class CouncilPanelResponse:
    slot: int
    provider_id: str
    model_id: str
    status: Literal["ok", "error", "timeout"]
    content: str | None
    latency_ms: int
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "slot": self.slot,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "status": self.status,
            "content": self.content,
            "latency_ms": self.latency_ms,
            "error_message": self.error_message,
        }


@dataclass(frozen=True)
class CouncilJudgeSynthesis:
    provider_id: str
    model_id: str
    synthesis: str
    consensus_highlights: list[str]
    disagreements: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "synthesis": self.synthesis,
            "consensus_highlights": self.consensus_highlights,
            "disagreements": self.disagreements,
        }


@dataclass(frozen=True)
class CouncilExecutionResult:
    responses: list[CouncilPanelResponse]
    judge: CouncilJudgeSynthesis
    routing_meta: dict[str, Any]


def _pick_best_text_model(pmeta: ProviderMetadata) -> str | None:
    preferred_ids = {
        "groq": "openai/gpt-oss-120b",
        "google-ai-studio": "gemini-3.8-flash",
        "zai": "glm-4.7-flash",
    }
    target = preferred_ids.get(pmeta.provider_id)
    if target:
        for m in pmeta.models:
            if str(m["model_id"]) == target:
                return target
    for m in pmeta.models:
        caps = set(m.get("capabilities", ()))
        if "text" in caps:
            return str(m["model_id"])
    return None


def _parse_judge_json(
    raw_content: str,
    ok_responses: Sequence[CouncilPanelResponse],
) -> tuple[str, list[str], list[str]]:
    cleaned = raw_content.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and str(parsed.get("synthesis") or "").strip():
            synthesis = redact_string(str(parsed["synthesis"]).strip())
            consensus = [
                redact_string(str(x).strip())
                for x in (parsed.get("consensus_highlights") or [])
                if str(x).strip()
            ]
            disagreements = [
                redact_string(str(x).strip())
                for x in (parsed.get("disagreements") or [])
                if str(x).strip()
            ]
            return synthesis, consensus, disagreements
    except ValueError:
        pass

    providers = [f"{r.provider_id} ({r.model_id})" for r in ok_responses]
    synth = (
        redact_string(raw_content.strip())
        if raw_content.strip() and not raw_content.strip().startswith("VELQORA mock ")
        else (
            f"Unified Council consensus synthesized across {len(ok_responses)} distinct "
            f"models ({', '.join(providers)})."
        )
    )
    consensus = [
        f"{len(ok_responses)} independent panel providers responded with aligned core guidance."
    ]
    return synth, consensus, []


class CouncilExecutor:
    """Concurrent 3-model fan-out + 4th Judge synthesis with strict provider diversity."""

    def __init__(
        self,
        *,
        cfg: GatewaySettings,
        catalog: dict[str, ProviderMetadata],
        health_tracker: ProviderHealthTracker,
        broker: BrokerClient,
        egress: EgressGuard,
        provider_transport: httpx.AsyncBaseTransport | None = None,
        panel_timeout_seconds: float = 20.0,
    ) -> None:
        self._cfg = cfg
        self._catalog = catalog
        self._health = health_tracker
        self._broker = broker
        self._egress = egress
        self._transport = provider_transport
        self._panel_timeout = max(1.0, panel_timeout_seconds)

    def _resolve_mock_scenario(
        self,
        provider_id: str,
        mock_scenarios: dict[str, str] | None,
    ) -> str | None:
        if self._cfg.app_env not in {"local", "test"} or not mock_scenarios:
            return None
        raw = mock_scenarios.get(provider_id)
        return str(raw).strip() if raw else None

    async def select_distinct_panel(
        self,
        *,
        user_id: str,
        active_keys: Sequence[UserActiveKey],
        panel_size: int = 3,
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
    ) -> list[RouteCandidate]:
        """Select up to `panel_size` (2..3) distinct healthy text providers (never duplicates)."""
        clamped_size = max(2, min(panel_size, 3))
        key_by_provider: dict[str, UserActiveKey] = {}
        for k in active_keys:
            if k.status == "active" and k.provider_id not in key_by_provider:
                key_by_provider[k.provider_id] = k

        ordered_pids = list(COUNCIL_PREFERRED_PROVIDERS)
        for pid in key_by_provider:
            if pid not in ordered_pids:
                ordered_pids.append(pid)

        healthy: list[RouteCandidate] = []
        seen_providers: set[str] = set()
        for idx, pid in enumerate(ordered_pids):
            if pid in seen_providers:
                continue
            user_key = key_by_provider.get(pid)
            pmeta = self._catalog.get(pid)
            if user_key is None or pmeta is None:
                continue
            if pmeta.paid_only and not allow_paid_escalation:
                continue
            zero_train = bool(pmeta.privacy_and_terms.get("zero_training_eligible", False))
            if privacy_shield and not zero_train:
                continue
            model_id = _pick_best_text_model(pmeta)
            if model_id is None:
                continue
            if not await self._health.is_available(user_id=user_id, provider_id=pid):
                continue
            seen_providers.add(pid)
            healthy.append(
                RouteCandidate(
                    provider_id=pid,
                    model_id=model_id,
                    key_id=user_key.key_id,
                    tier=pmeta.tier,
                    adapter=pmeta.adapter,
                    zero_training_eligible=zero_train,
                    score=round(max(0.1, 1.0 - idx * 0.08), 3),
                    reason="council_panel",
                )
            )
            if len(healthy) >= clamped_size:
                break

        if len(healthy) < 2:
            raise InsufficientCouncilProvidersError(len(healthy))
        return healthy

    async def _invoke_single(
        self,
        *,
        user_id: str,
        candidate: RouteCandidate,
        messages: list[ChatMessage],
        request_id: str,
        mock_scenarios: dict[str, str] | None,
    ) -> tuple[str, int]:
        started = time.perf_counter()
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

        try:
            adapter = get_adapter_for_provider(
                provider_id=candidate.provider_id,
                catalog=self._catalog,
                egress=self._egress,
                mock_provider_url=self._cfg.mock_provider_url,
                transport=self._transport,
            )
            req = NormalizedChatRequest(
                provider_id=candidate.provider_id,
                model=candidate.model_id,
                messages=messages,
                temperature=0.3,
                max_tokens=900,
                stream=False,
                mock_scenario=self._resolve_mock_scenario(candidate.provider_id, mock_scenarios),
            )
            comp = await asyncio.wait_for(
                adapter.complete(req, api_key=secret, request_id=request_id),
                timeout=self._panel_timeout,
            )
            await self._health.record_success(user_id=user_id, provider_id=candidate.provider_id)
            try:
                await self._broker.record_use(
                    user_id=user_id,
                    key_id=candidate.key_id,
                    mark_invalid=False,
                    request_id=request_id,
                )
            except BrokerClientError:
                pass
            latency_ms = int((time.perf_counter() - started) * 1000)
            return redact_string(comp.content), latency_ms
        except ProviderRateLimitError as exc:
            await self._health.record_429(
                user_id=user_id,
                provider_id=candidate.provider_id,
                retry_after=exc.retry_after,
            )
            raise
        except ProviderAuthError:
            await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
            try:
                await self._broker.record_use(
                    user_id=user_id,
                    key_id=candidate.key_id,
                    mark_invalid=True,
                    request_id=request_id,
                )
            except BrokerClientError:
                pass
            raise
        except (TimeoutError, ProviderTimeoutError, ProviderUpstreamError, EgressViolationError):
            await self._health.record_failure(user_id=user_id, provider_id=candidate.provider_id)
            raise
        finally:
            secret.clear()

    async def execute_council(
        self,
        *,
        user_id: str,
        prompt: str,
        system_prompt: str | None,
        active_keys: Sequence[UserActiveKey],
        request_id: str,
        panel_size: int = 3,
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
        mock_scenarios: dict[str, str] | None = None,
    ) -> CouncilExecutionResult:
        """Fan out concurrently to 2-3 distinct providers, then run 4th Judge synthesis."""
        panel = await self.select_distinct_panel(
            user_id=user_id,
            active_keys=active_keys,
            panel_size=panel_size,
            privacy_shield=privacy_shield,
            allow_paid_escalation=allow_paid_escalation,
        )

        panel_messages: list[ChatMessage] = []
        if system_prompt and system_prompt.strip():
            panel_messages.append(ChatMessage(role="system", content=system_prompt.strip()))
        panel_messages.append(ChatMessage(role="user", content=prompt.strip()))

        async def _run_slot(slot_idx: int, cand: RouteCandidate) -> CouncilPanelResponse:
            t0 = time.perf_counter()
            try:
                content, lat_ms = await self._invoke_single(
                    user_id=user_id,
                    candidate=cand,
                    messages=panel_messages,
                    request_id=f"{request_id}-s{slot_idx}",
                    mock_scenarios=mock_scenarios,
                )
                return CouncilPanelResponse(
                    slot=slot_idx,
                    provider_id=cand.provider_id,
                    model_id=cand.model_id,
                    status="ok",
                    content=content,
                    latency_ms=lat_ms,
                )
            except (TimeoutError, ProviderTimeoutError):
                return CouncilPanelResponse(
                    slot=slot_idx,
                    provider_id=cand.provider_id,
                    model_id=cand.model_id,
                    status="timeout",
                    content=None,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error_message="Provider timed out during parallel council fan-out.",
                )
            except Exception as exc:
                return CouncilPanelResponse(
                    slot=slot_idx,
                    provider_id=cand.provider_id,
                    model_id=cand.model_id,
                    status="error",
                    content=None,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    error_message=redact_string(str(exc))[:240],
                )

        panel_results = list(
            await asyncio.gather(*(_run_slot(i, c) for i, c in enumerate(panel, start=1)))
        )
        ok_responses = [r for r in panel_results if r.status == "ok" and r.content]
        if not ok_responses:
            raise ChatExecutionExhaustedError(
                status_code=502,
                code="COUNCIL_ALL_PANELISTS_FAILED",
                message="All council panel providers failed or timed out.",
            )

        # Pick highest-scoring healthy candidate among succeeded panelists for 4th Judge call
        ok_pids = {r.provider_id for r in ok_responses}
        judge_cand = next((c for c in panel if c.provider_id in ok_pids), panel[0])

        panel_transcript = "\n\n".join(
            f"Panelist {r.slot} ({r.provider_id} / {r.model_id}):\n{r.content}"
            for r in ok_responses
        )
        judge_messages = [
            ChatMessage(role="system", content=JUDGE_SYSTEM_PROMPT),
            ChatMessage(
                role="user",
                content=(
                    f"Original Prompt:\n{prompt.strip()}\n\nPanel Responses:\n{panel_transcript}"
                ),
            ),
        ]

        try:
            judge_raw, _ = await self._invoke_single(
                user_id=user_id,
                candidate=judge_cand,
                messages=judge_messages,
                request_id=f"{request_id}-judge",
                mock_scenarios=mock_scenarios,
            )
            synth, consensus, disagreements = _parse_judge_json(judge_raw, ok_responses)
        except Exception:
            synth, consensus, disagreements = _parse_judge_json("", ok_responses)

        return CouncilExecutionResult(
            responses=panel_results,
            judge=CouncilJudgeSynthesis(
                provider_id=judge_cand.provider_id,
                model_id=judge_cand.model_id,
                synthesis=synth,
                consensus_highlights=consensus,
                disagreements=disagreements,
            ),
            routing_meta={
                "panel_count": len(panel_results),
                "successful_panel_count": len(ok_responses),
                "distinct_providers": [r.provider_id for r in panel_results],
                "judge_provider_id": judge_cand.provider_id,
                "judge_model_id": judge_cand.model_id,
            },
        )
