"""Auto-Router, Redis Circuit Breakers & 2-of-3 Tier 1 Workspace Gate (Trust Zone 3)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from ..core.kill_switch import KillSwitchStore
from .registry import ProviderMetadata

MAX_RETRY_AFTER_SECONDS = 86400

AGENT_MODE_PROFILES_BY_CANONICAL: dict[str, AgentModeProfile] = {}


@dataclass(frozen=True)
class UserActiveKey:
    """Projection of vault.key_metadata row visible to Trust Zone 3 (zero secrets)."""

    key_id: str
    provider_id: str
    status: str


@dataclass(frozen=True)
class AgentModeProfile:
    """Routing capability profile for one of VELQORA's 8 specialized agent modes."""

    mode: str
    required_capabilities: tuple[str, ...]
    preferred_capabilities: tuple[str, ...]
    min_context_window: int
    preferred_providers: tuple[str, ...]
    allow_capability_fallback: bool = False
    task_fit_weight: float = 0.45
    quota_weight: float = 0.25
    speed_weight: float = 0.20
    reliability_weight: float = 0.10


@dataclass(frozen=True)
class ProviderHealthState:
    """Current circuit-breaker / cooldown status for a (user_id, provider_id) tuple."""

    state: Literal["healthy", "cooling_down", "circuit_open"]
    retry_after_seconds: int = 0
    recent_failures: int = 0


@dataclass(frozen=True)
class RouteCandidate:
    """Single ranked (provider_id, model_id, key_id) execution candidate."""

    provider_id: str
    model_id: str
    key_id: str
    tier: str
    adapter: str
    zero_training_eligible: bool
    score: float
    reason: str


@dataclass(frozen=True)
class WorkspaceGateStatus:
    """2-of-3 Mandatory Starter (Tier 1) workspace unlock check."""

    allowed: bool
    active_tier1_count: int
    required_tier1_count: int = 2
    active_tier1_providers: tuple[str, ...] = ()


class ProviderHealthTracker(Protocol):
    """Per-user, per-provider cooldown and circuit-breaker state tracker (zero secrets)."""

    async def is_available(self, *, user_id: str, provider_id: str) -> bool: ...

    async def get_health(self, *, user_id: str, provider_id: str) -> ProviderHealthState: ...

    async def record_429(
        self,
        *,
        user_id: str,
        provider_id: str,
        retry_after: int | None = None,
    ) -> int: ...

    async def record_failure(self, *, user_id: str, provider_id: str) -> ProviderHealthState: ...

    async def record_success(self, *, user_id: str, provider_id: str) -> None: ...


class RedisProviderHealthTracker:
    """Redis-backed cooldown & circuit-breaker tracker (stores IDs, counts & TTLs only)."""

    def __init__(
        self,
        redis_client: Any,
        *,
        prefix: str = "velqora:cb:",
        default_cooldown_seconds: int = 60,
        failure_threshold: int = 3,
        failure_window_seconds: int = 120,
        circuit_open_seconds: int = 60,
    ) -> None:
        self._redis = redis_client
        self._prefix = prefix
        self._default_cooldown_seconds = max(1, default_cooldown_seconds)
        self._failure_threshold = max(1, failure_threshold)
        self._failure_window_seconds = max(1, failure_window_seconds)
        self._circuit_open_seconds = max(1, circuit_open_seconds)

    def _cooldown_key(self, user_id: str, provider_id: str) -> str:
        return f"{self._prefix}cooldown:{user_id}:{provider_id}"

    def _failures_key(self, user_id: str, provider_id: str) -> str:
        return f"{self._prefix}failures:{user_id}:{provider_id}"

    def _open_key(self, user_id: str, provider_id: str) -> str:
        return f"{self._prefix}open:{user_id}:{provider_id}"

    async def get_health(self, *, user_id: str, provider_id: str) -> ProviderHealthState:
        cd_ttl = int(await self._redis.ttl(self._cooldown_key(user_id, provider_id)))
        if cd_ttl > 0:
            return ProviderHealthState(
                state="cooling_down",
                retry_after_seconds=cd_ttl,
                recent_failures=0,
            )

        open_ttl = int(await self._redis.ttl(self._open_key(user_id, provider_id)))
        failures_raw = await self._redis.get(self._failures_key(user_id, provider_id))
        recent_failures = int(failures_raw) if failures_raw is not None else 0
        if open_ttl > 0:
            return ProviderHealthState(
                state="circuit_open",
                retry_after_seconds=open_ttl,
                recent_failures=recent_failures,
            )

        return ProviderHealthState(
            state="healthy",
            retry_after_seconds=0,
            recent_failures=recent_failures,
        )

    async def is_available(self, *, user_id: str, provider_id: str) -> bool:
        health = await self.get_health(user_id=user_id, provider_id=provider_id)
        return health.state == "healthy"

    async def record_429(
        self,
        *,
        user_id: str,
        provider_id: str,
        retry_after: int | None = None,
    ) -> int:
        ttl = (
            max(1, min(retry_after, MAX_RETRY_AFTER_SECONDS))
            if retry_after is not None
            else self._default_cooldown_seconds
        )
        await self._redis.set(self._cooldown_key(user_id, provider_id), "1", ex=ttl)
        return ttl

    async def record_failure(self, *, user_id: str, provider_id: str) -> ProviderHealthState:
        fail_key = self._failures_key(user_id, provider_id)
        count = int(await self._redis.incr(fail_key))
        if count == 1:
            await self._redis.expire(fail_key, self._failure_window_seconds)
        if count >= self._failure_threshold:
            await self._redis.set(
                self._open_key(user_id, provider_id),
                "1",
                ex=self._circuit_open_seconds,
            )
            return ProviderHealthState(
                state="circuit_open",
                retry_after_seconds=self._circuit_open_seconds,
                recent_failures=count,
            )
        return ProviderHealthState(
            state="healthy",
            retry_after_seconds=0,
            recent_failures=count,
        )

    async def record_success(self, *, user_id: str, provider_id: str) -> None:
        await self._redis.delete(
            self._failures_key(user_id, provider_id),
            self._open_key(user_id, provider_id),
        )


class InMemoryProviderHealthTracker:
    """Deterministic in-memory circuit-breaker & cooldown tracker for local/unit tests."""

    def __init__(
        self,
        *,
        default_cooldown_seconds: int = 60,
        failure_threshold: int = 3,
        failure_window_seconds: int = 120,
        circuit_open_seconds: int = 60,
    ) -> None:
        self._default_cooldown_seconds = max(1, default_cooldown_seconds)
        self._failure_threshold = max(1, failure_threshold)
        self._failure_window_seconds = max(1, failure_window_seconds)
        self._circuit_open_seconds = max(1, circuit_open_seconds)
        self._cooldowns: dict[tuple[str, str], float] = {}
        self._open_circuits: dict[tuple[str, str], float] = {}
        self._failures: dict[tuple[str, str], tuple[int, float]] = {}

    def _prune(self, key: tuple[str, str], now: float) -> None:
        cd_exp = self._cooldowns.get(key)
        if cd_exp is not None and cd_exp <= now:
            del self._cooldowns[key]
        op_exp = self._open_circuits.get(key)
        if op_exp is not None and op_exp <= now:
            del self._open_circuits[key]
        fail_entry = self._failures.get(key)
        if fail_entry is not None and fail_entry[1] <= now:
            del self._failures[key]

    async def get_health(self, *, user_id: str, provider_id: str) -> ProviderHealthState:
        now = time.monotonic()
        key = (user_id, provider_id)
        self._prune(key, now)

        fail_entry = self._failures.get(key)
        recent_failures = fail_entry[0] if fail_entry is not None else 0

        cd_exp = self._cooldowns.get(key)
        if cd_exp is not None and cd_exp > now:
            return ProviderHealthState(
                state="cooling_down",
                retry_after_seconds=max(1, int(round(cd_exp - now))),
                recent_failures=recent_failures,
            )

        op_exp = self._open_circuits.get(key)
        if op_exp is not None and op_exp > now:
            return ProviderHealthState(
                state="circuit_open",
                retry_after_seconds=max(1, int(round(op_exp - now))),
                recent_failures=recent_failures,
            )

        return ProviderHealthState(
            state="healthy",
            retry_after_seconds=0,
            recent_failures=recent_failures,
        )

    async def is_available(self, *, user_id: str, provider_id: str) -> bool:
        health = await self.get_health(user_id=user_id, provider_id=provider_id)
        return health.state == "healthy"

    async def record_429(
        self,
        *,
        user_id: str,
        provider_id: str,
        retry_after: int | None = None,
    ) -> int:
        ttl = (
            max(1, min(retry_after, MAX_RETRY_AFTER_SECONDS))
            if retry_after is not None
            else self._default_cooldown_seconds
        )
        self._cooldowns[(user_id, provider_id)] = time.monotonic() + ttl
        return ttl

    async def record_failure(self, *, user_id: str, provider_id: str) -> ProviderHealthState:
        now = time.monotonic()
        key = (user_id, provider_id)
        self._prune(key, now)
        prev = self._failures.get(key)
        count = (prev[0] + 1) if prev is not None else 1
        expires_at = prev[1] if prev is not None else (now + self._failure_window_seconds)
        self._failures[key] = (count, expires_at)

        if count >= self._failure_threshold:
            self._open_circuits[key] = now + self._circuit_open_seconds
            return ProviderHealthState(
                state="circuit_open",
                retry_after_seconds=self._circuit_open_seconds,
                recent_failures=count,
            )

        return ProviderHealthState(
            state="healthy",
            retry_after_seconds=0,
            recent_failures=count,
        )

    async def record_success(self, *, user_id: str, provider_id: str) -> None:
        key = (user_id, provider_id)
        self._open_circuits.pop(key, None)
        self._failures.pop(key, None)


_EIGHT_AGENT_PROFILES: tuple[AgentModeProfile, ...] = (
    AgentModeProfile(
        mode="general",
        required_capabilities=("text",),
        preferred_capabilities=("tool_calling",),
        min_context_window=32000,
        preferred_providers=(
            "groq",
            "google-ai-studio",
            "openrouter-free",
            "cloudflare-workers-ai",
            "zai",
        ),
    ),
    AgentModeProfile(
        mode="coding",
        required_capabilities=("text", "coding"),
        preferred_capabilities=("tool_calling", "long_context"),
        min_context_window=128000,
        preferred_providers=(
            "groq",
            "google-ai-studio",
            "zai",
            "openrouter-free",
            "nvidia-nim",
            "cloudflare-workers-ai",
        ),
    ),
    AgentModeProfile(
        mode="deep_research",
        required_capabilities=("text", "long_context"),
        preferred_capabilities=("long_context", "tool_calling"),
        min_context_window=200000,
        preferred_providers=(
            "google-ai-studio",
            "zai",
            "cohere-trial",
            "groq",
            "openrouter-free",
        ),
        allow_capability_fallback=True,
    ),
    AgentModeProfile(
        mode="data_analyst",
        required_capabilities=("text", "coding"),
        preferred_capabilities=("tool_calling", "long_context"),
        min_context_window=128000,
        preferred_providers=(
            "google-ai-studio",
            "groq",
            "nvidia-nim",
            "zai",
            "openrouter-free",
        ),
    ),
    AgentModeProfile(
        mode="vision",
        required_capabilities=("text", "vision_in"),
        preferred_capabilities=("long_context", "tool_calling"),
        min_context_window=128000,
        preferred_providers=("google-ai-studio", "groq", "zai"),
    ),
    AgentModeProfile(
        mode="image_studio",
        required_capabilities=("text",),
        preferred_capabilities=("tool_calling",),
        min_context_window=32000,
        preferred_providers=(
            "groq",
            "google-ai-studio",
            "cloudflare-workers-ai",
            "openrouter-free",
        ),
    ),
    AgentModeProfile(
        mode="voice_studio",
        required_capabilities=("text",),
        preferred_capabilities=("tool_calling",),
        min_context_window=32000,
        preferred_providers=("groq", "google-ai-studio", "openrouter-free"),
        task_fit_weight=0.30,
        quota_weight=0.25,
        speed_weight=0.35,
        reliability_weight=0.10,
    ),
    AgentModeProfile(
        mode="council",
        required_capabilities=("text",),
        preferred_capabilities=("coding", "long_context", "tool_calling"),
        min_context_window=128000,
        preferred_providers=(
            "google-ai-studio",
            "groq",
            "openrouter-free",
            "zai",
            "nvidia-nim",
        ),
    ),
)

AGENT_MODE_PROFILES: dict[str, AgentModeProfile] = {p.mode: p for p in _EIGHT_AGENT_PROFILES}

AGENT_MODE_ALIASES: dict[str, str] = {
    "general": "general",
    "general_chat": "general",
    "general-chat": "general",
    "orchestrator": "general",
    "fast_chat": "general",
    "fast-chat": "general",
    "writing": "general",
    "creative": "general",
    "coding": "coding",
    "code": "coding",
    "code_architect": "coding",
    "code-architect": "coding",
    "architect": "coding",
    "security_review": "coding",
    "security": "coding",
    "deep_research": "deep_research",
    "deep-research": "deep_research",
    "deep_research_rag": "deep_research",
    "deep-research-rag": "deep_research",
    "research": "deep_research",
    "rag": "deep_research",
    "data_analyst": "data_analyst",
    "data-analyst": "data_analyst",
    "data": "data_analyst",
    "math": "data_analyst",
    "excel": "data_analyst",
    "vision": "vision",
    "multimodal": "vision",
    "image_studio": "image_studio",
    "image-studio": "image_studio",
    "image": "image_studio",
    "voice_studio": "voice_studio",
    "voice-studio": "voice_studio",
    "audio_studio": "voice_studio",
    "voice": "voice_studio",
    "council": "council",
    "council_consensus": "council",
    "council-consensus": "council",
}

_TIER_ORDER: dict[str, int] = {
    "tier_1": 0,
    "tier_2": 1,
    "tier_3": 2,
    "tier_4": 3,
    "overflow": 4,
}


def resolve_agent_mode(mode: str | None) -> AgentModeProfile:
    """Resolve user-supplied agent_mode (or alias) to one of the 8 canonical profiles."""
    normalized = (mode or "general").strip().lower()
    canonical = AGENT_MODE_ALIASES.get(normalized, "general")
    return AGENT_MODE_PROFILES[canonical]


def evaluate_tier1_workspace_gate(
    user_keys: Sequence[UserActiveKey],
    catalog: dict[str, ProviderMetadata],
    *,
    required_count: int = 2,
) -> WorkspaceGateStatus:
    """Require >= 2 active distinct Tier 1 provider keys before unlocking chat execution."""
    active_tier1: list[str] = []
    seen: set[str] = set()
    for key in user_keys:
        if key.status != "active":
            continue
        meta = catalog.get(key.provider_id)
        if meta is not None and meta.tier == "tier_1" and key.provider_id not in seen:
            seen.add(key.provider_id)
            active_tier1.append(key.provider_id)
    active_sorted = tuple(sorted(active_tier1))
    return WorkspaceGateStatus(
        allowed=len(active_sorted) >= required_count,
        active_tier1_count=len(active_sorted),
        required_tier1_count=required_count,
        active_tier1_providers=active_sorted,
    )


class ModelCompatibilityError(RuntimeError):
    """Hard Execution Guard error raised before any outbound call on incompatible manual model."""

    def __init__(
        self,
        *,
        requested_model: str,
        missing_capabilities: list[str],
        compatible_models: list[str],
        auto_mode_available: bool,
    ) -> None:
        self.status_code = 422
        self.code = "INCOMPATIBLE_MODEL"
        self.requested_model = requested_model
        self.missing_capabilities = missing_capabilities
        self.compatible_models = compatible_models
        self.auto_mode_available = auto_mode_available
        missing_str = ", ".join(missing_capabilities)
        if compatible_models:
            sample = ", ".join(compatible_models[:4])
            msg = (
                f"Selected model '{requested_model}' lacks required capability: {missing_str}. "
                f"Choose a compatible configured model ({sample}) or switch to Auto Mode."
            )
        else:
            msg = (
                f"Selected model '{requested_model}' lacks required capability: {missing_str}. "
                "Connect a compatible provider key or switch to Auto Mode."
            )
        super().__init__(msg)
        self.message = msg


class AutoRouter:
    """4-stage BYOK Auto-Router across Tiers 1-4 and 8 specialized agent modes."""

    def __init__(
        self,
        *,
        catalog: dict[str, ProviderMetadata],
        health_tracker: ProviderHealthTracker,
        kill_switch_store: KillSwitchStore | None = None,
    ) -> None:
        self._catalog = catalog
        self._health = health_tracker
        self._kill_switch = kill_switch_store

    @staticmethod
    def _is_zero_training(meta: ProviderMetadata) -> bool:
        return bool(meta.privacy_and_terms.get("zero_training_eligible", False))

    @staticmethod
    def _is_paid_tier(meta: ProviderMetadata) -> bool:
        return bool(meta.paid_only or meta.tier == "tier_4")

    @staticmethod
    def _score_candidate(
        *,
        profile: AgentModeProfile,
        meta: ProviderMetadata,
        model_info: dict[str, Any],
        health: ProviderHealthState,
        estimated_prompt_tokens: int,
    ) -> float:
        caps = set(model_info.get("capabilities", []))
        pref_caps = profile.preferred_capabilities
        cap_hits = sum(1 for c in pref_caps if c in caps)
        cap_ratio = (cap_hits / len(pref_caps)) if pref_caps else 1.0

        raw_ctx = model_info.get("context_window")
        ctx_window = int(raw_ctx) if isinstance(raw_ctx, int) and raw_ctx > 0 else 0
        required_ctx = max(profile.min_context_window, estimated_prompt_tokens, 1)
        if ctx_window >= required_ctx:
            ctx_score = min(1.0, 0.75 + 0.25 * min(ctx_window / 1_000_000, 1.0))
        elif ctx_window > 0:
            ctx_score = max(0.1, ctx_window / required_ctx * 0.7)
        else:
            ctx_score = 0.2

        if meta.provider_id in profile.preferred_providers:
            rank_idx = profile.preferred_providers.index(meta.provider_id)
            affinity = max(0.3, 1.0 - (rank_idx * 0.12))
        else:
            affinity = 0.25

        task_fit = (0.45 * affinity) + (0.30 * cap_ratio) + (0.25 * ctx_score)

        rpm = float(meta.rate_limits.get("rpm", 15) or 15)
        quota_headroom = min(1.0, rpm / 60.0)
        if meta.tier == "tier_1":
            quota_headroom = min(1.0, quota_headroom + 0.2)

        ttft_ms = float(meta.rate_limits.get("ttft_timeout_ms", 15000) or 15000)
        speed_score = max(0.2, min(1.0, 15000.0 / ttft_ms))
        if meta.provider_id == "groq":
            speed_score = 1.0

        reliability = max(0.2, 1.0 - (0.2 * health.recent_failures))

        return round(
            (profile.task_fit_weight * task_fit)
            + (profile.quota_weight * quota_headroom)
            + (profile.speed_weight * speed_score)
            + (profile.reliability_weight * reliability),
            6,
        )

    @staticmethod
    def _matches_explicit_model(
        *,
        requested_model: str,
        provider_id: str,
        model_id: str,
    ) -> bool:
        target = requested_model.strip()
        return target == model_id or target in {
            f"{provider_id}:{model_id}",
            f"{provider_id}/{model_id}",
        }

    def check_manual_model_compatibility(
        self,
        *,
        user_keys: Sequence[UserActiveKey],
        model: str,
        agent_mode: str = "general",
        extra_required_capabilities: Sequence[str] = (),
        allow_paid_escalation: bool = False,
        privacy_shield: bool = False,
    ) -> None:
        """Hard Execution Guard: block incompatible manual model before outbound calls."""
        requested = (model or "auto").strip()
        if not requested or requested.lower() == "auto":
            return

        profile = resolve_agent_mode(agent_mode)
        required_caps = set(profile.required_capabilities) | set(extra_required_capabilities)

        matched_caps: set[str] | None = None
        compatible_models: list[str] = []

        for key in user_keys:
            if key.status != "active":
                continue
            meta = self._catalog.get(key.provider_id)
            if meta is None:
                continue
            if privacy_shield and not self._is_zero_training(meta):
                continue

            is_paid = self._is_paid_tier(meta)
            for mod in meta.models:
                if not bool(mod.get("default_enabled", True)):
                    continue
                mid = str(mod.get("model_id", "")).strip()
                caps = set(mod.get("capabilities", []))
                if required_caps.issubset(caps) and (not is_paid or allow_paid_escalation):
                    label = f"{meta.provider_id}/{mid}"
                    if label not in compatible_models:
                        compatible_models.append(label)
                if self._matches_explicit_model(
                    requested_model=requested,
                    provider_id=meta.provider_id,
                    model_id=mid,
                ):
                    matched_caps = caps

        if matched_caps is None:
            # Also check catalog broadly in case user explicitly named a known text-only model
            for meta in self._catalog.values():
                for mod in meta.models:
                    mid = str(mod.get("model_id", "")).strip()
                    if self._matches_explicit_model(
                        requested_model=requested,
                        provider_id=meta.provider_id,
                        model_id=mid,
                    ):
                        matched_caps = set(mod.get("capabilities", []))
                        break
                if matched_caps is not None:
                    break

        if matched_caps is not None:
            missing = sorted(required_caps - matched_caps)
            if missing:
                raise ModelCompatibilityError(
                    requested_model=requested,
                    missing_capabilities=missing,
                    compatible_models=compatible_models,
                    auto_mode_available=len(compatible_models) > 0,
                )

    async def select_candidates(
        self,
        *,
        user_id: str,
        user_keys: Sequence[UserActiveKey],
        model: str = "auto",
        agent_mode: str = "general",
        privacy_shield: bool = False,
        allow_paid_escalation: bool = False,
        estimated_prompt_tokens: int = 0,
    ) -> list[RouteCandidate]:
        """Return ordered RouteCandidates (max 1 model per distinct active key)."""
        profile = resolve_agent_mode(agent_mode)
        requested_model = (model or "auto").strip()
        is_auto = requested_model.lower() == "auto"

        # Pre-filter active eligible user keys & resolve Redis health state once per provider
        eligible_keys: list[tuple[UserActiveKey, ProviderMetadata, ProviderHealthState]] = []
        health_cache: dict[str, ProviderHealthState] = {}
        ks_state = await self._kill_switch.get_state() if self._kill_switch is not None else None
        if ks_state is not None and ks_state.global_decrypt_disabled:
            return []

        for key in user_keys:
            if key.status != "active":
                continue
            if ks_state is not None and ks_state.is_provider_disabled(key.provider_id):
                continue
            meta = self._catalog.get(key.provider_id)
            if meta is None:
                continue
            is_paid = self._is_paid_tier(meta)
            if is_paid and not allow_paid_escalation:
                if is_auto:
                    continue
                # Explicit manual selection of a paid Tier 4 model is permitted even when
                # Auto Mode paid escalation is disabled.
                matches_any_explicit = any(
                    bool(m.get("default_enabled", True))
                    and self._matches_explicit_model(
                        requested_model=requested_model,
                        provider_id=meta.provider_id,
                        model_id=str(m.get("model_id", "")).strip(),
                    )
                    for m in meta.models
                )
                if not matches_any_explicit:
                    continue
            if privacy_shield and not self._is_zero_training(meta):
                continue

            if key.provider_id not in health_cache:
                health_cache[key.provider_id] = await self._health.get_health(
                    user_id=user_id,
                    provider_id=key.provider_id,
                )
            health = health_cache[key.provider_id]
            if health.state != "healthy":
                continue
            eligible_keys.append((key, meta, health))

        if not eligible_keys:
            return []

        explicit_match: RouteCandidate | None = None
        scored_fallbacks: list[tuple[int, float, int, str, str, str, RouteCandidate]] = []

        # Attempt strict profile capability match first; optionally fall back to basic "text"
        # for profiles like deep_research if user has no healthy long_context keys yet.
        required_caps = set(profile.required_capabilities)
        has_strict_match = any(
            required_caps.issubset(set(m.get("capabilities", [])))
            for _, meta, _ in eligible_keys
            for m in meta.models
            if bool(m.get("default_enabled", True))
        )
        effective_required = (
            required_caps
            if (has_strict_match or not profile.allow_capability_fallback)
            else {"text"}
        )

        for key, meta, health in eligible_keys:
            zero_training = self._is_zero_training(meta)
            is_paid = self._is_paid_tier(meta)
            tier_rank = _TIER_ORDER.get(meta.tier, 9)
            best_for_key: tuple[float, RouteCandidate] | None = None

            for model_info in meta.models:
                if not bool(model_info.get("default_enabled", True)):
                    continue
                model_id = str(model_info.get("model_id", "")).strip()
                caps = set(model_info.get("capabilities", []))
                if not model_id or "text" not in caps:
                    continue

                raw_ctx = model_info.get("context_window")
                if (
                    estimated_prompt_tokens > 0
                    and isinstance(raw_ctx, int)
                    and raw_ctx > 0
                    and raw_ctx < estimated_prompt_tokens
                ):
                    continue

                if not is_auto and self._matches_explicit_model(
                    requested_model=requested_model,
                    provider_id=meta.provider_id,
                    model_id=model_id,
                ):
                    score = self._score_candidate(
                        profile=profile,
                        meta=meta,
                        model_info=model_info,
                        health=health,
                        estimated_prompt_tokens=estimated_prompt_tokens,
                    )
                    explicit_cand = RouteCandidate(
                        provider_id=meta.provider_id,
                        model_id=model_id,
                        key_id=key.key_id,
                        tier=meta.tier,
                        adapter=meta.adapter,
                        zero_training_eligible=zero_training,
                        score=score + 1.0,
                        reason=f"explicit:{profile.mode}",
                    )
                    if explicit_match is None or explicit_cand.score > explicit_match.score:
                        explicit_match = explicit_cand

                if is_paid and not allow_paid_escalation:
                    continue

                if not effective_required.issubset(caps):
                    continue

                score = self._score_candidate(
                    profile=profile,
                    meta=meta,
                    model_info=model_info,
                    health=health,
                    estimated_prompt_tokens=estimated_prompt_tokens,
                )
                cand = RouteCandidate(
                    provider_id=meta.provider_id,
                    model_id=model_id,
                    key_id=key.key_id,
                    tier=meta.tier,
                    adapter=meta.adapter,
                    zero_training_eligible=zero_training,
                    score=score,
                    reason=f"auto:{profile.mode}",
                )
                if best_for_key is None or cand.score > best_for_key[0]:
                    best_for_key = (score, cand)

            if best_for_key is not None:
                cand_score, cand_obj = best_for_key
                scored_fallbacks.append(
                    (
                        1 if is_paid else 0,
                        -cand_score,
                        tier_rank,
                        cand_obj.provider_id,
                        cand_obj.model_id,
                        cand_obj.key_id,
                        cand_obj,
                    )
                )

        scored_fallbacks.sort(
            key=lambda item: (item[0], item[1], item[2], item[3], item[4], item[5])
        )
        ordered = [item[6] for item in scored_fallbacks]

        if not is_auto:
            if explicit_match is None:
                return []
            deduped = [explicit_match]
            for item in ordered:
                if item.key_id != explicit_match.key_id:
                    deduped.append(item)
            return deduped

        return ordered
