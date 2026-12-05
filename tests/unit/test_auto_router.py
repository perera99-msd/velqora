"""Unit tests for AutoRouter, Redis/InMemory ProviderHealthTracker, Gate, and Deduplication."""

from __future__ import annotations

import pytest

from api.app.gateway.executor import (
    StreamContinuationDeduplicator,
    deduplicate_continuation_text,
)
from api.app.gateway.registry import get_provider_catalog_map
from api.app.gateway.router import (
    AGENT_MODE_PROFILES,
    AutoRouter,
    InMemoryProviderHealthTracker,
    RedisProviderHealthTracker,
    UserActiveKey,
    evaluate_tier1_workspace_gate,
    resolve_agent_mode,
)


class _FakeAsyncRedis:
    """Minimal async Redis stub asserting zero secret keys or values enter cache."""

    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def ttl(self, key: str) -> int:
        return self.ttls.get(key, -2)

    async def get(self, key: str) -> str | None:
        return self.kv.get(key)

    async def set(self, key: str, value: str, *, ex: int) -> bool:
        self.kv[key] = str(value)
        self.ttls[key] = int(ex)
        return True

    async def incr(self, key: str) -> int:
        next_val = int(self.kv.get(key, "0")) + 1
        self.kv[key] = str(next_val)
        return next_val

    async def expire(self, key: str, seconds: int) -> bool:
        self.ttls[key] = int(seconds)
        return True

    async def delete(self, *keys: str) -> int:
        deleted = 0
        for key in keys:
            if key in self.kv or key in self.ttls:
                deleted += 1
            self.kv.pop(key, None)
            self.ttls.pop(key, None)
        return deleted


def test_tier1_workspace_gate_requires_two_distinct_active_tier1_keys() -> None:
    catalog = get_provider_catalog_map()

    assert not evaluate_tier1_workspace_gate([], catalog).allowed
    assert evaluate_tier1_workspace_gate([], catalog).active_tier1_count == 0

    one_t1_two_t2 = [
        UserActiveKey(key_id="k1", provider_id="groq", status="active"),
        UserActiveKey(key_id="k2", provider_id="zai", status="active"),
        UserActiveKey(key_id="k3", provider_id="nvidia-nim", status="active"),
    ]
    gate_one = evaluate_tier1_workspace_gate(one_t1_two_t2, catalog)
    assert not gate_one.allowed
    assert gate_one.active_tier1_count == 1
    assert gate_one.active_tier1_providers == ("groq",)

    duplicate_same_t1 = [
        UserActiveKey(key_id="k1", provider_id="groq", status="active"),
        UserActiveKey(key_id="k2", provider_id="groq", status="active"),
    ]
    assert not evaluate_tier1_workspace_gate(duplicate_same_t1, catalog).allowed

    one_active_one_invalid = [
        UserActiveKey(key_id="k1", provider_id="groq", status="active"),
        UserActiveKey(key_id="k2", provider_id="google-ai-studio", status="invalid"),
    ]
    assert not evaluate_tier1_workspace_gate(one_active_one_invalid, catalog).allowed

    two_distinct_t1 = [
        UserActiveKey(key_id="k1", provider_id="groq", status="active"),
        UserActiveKey(key_id="k2", provider_id="google-ai-studio", status="active"),
    ]
    gate_ok = evaluate_tier1_workspace_gate(two_distinct_t1, catalog)
    assert gate_ok.allowed
    assert gate_ok.active_tier1_count == 2
    assert gate_ok.active_tier1_providers == ("google-ai-studio", "groq")


def test_agent_mode_profiles_and_aliases_cover_all_eight_modes() -> None:
    assert len(AGENT_MODE_PROFILES) == 8
    for mode in (
        "general",
        "coding",
        "deep_research",
        "data_analyst",
        "vision",
        "image_studio",
        "voice_studio",
        "council",
    ):
        assert resolve_agent_mode(mode).mode == mode
    assert resolve_agent_mode("code_architect").mode == "coding"
    assert resolve_agent_mode("deep-research-rag").mode == "deep_research"
    assert resolve_agent_mode("multimodal").mode == "vision"
    assert resolve_agent_mode("unknown-mode").mode == "general"


@pytest.mark.asyncio
async def test_auto_router_all_eight_modes_and_constraints() -> None:
    catalog = get_provider_catalog_map()
    tracker = InMemoryProviderHealthTracker()
    router = AutoRouter(catalog=catalog, health_tracker=tracker)

    user_keys = [
        UserActiveKey(
            key_id="k-google", provider_id="google-ai-studio", status="active"
        ),
        UserActiveKey(key_id="k-groq", provider_id="groq", status="active"),
        UserActiveKey(key_id="k-or", provider_id="openrouter-free", status="active"),
        UserActiveKey(key_id="k-zai", provider_id="zai", status="active"),
        UserActiveKey(key_id="k-ant", provider_id="anthropic", status="active"),
    ]

    for mode in AGENT_MODE_PROFILES:
        cands = await router.select_candidates(
            user_id="user-1",
            user_keys=user_keys,
            model="auto",
            agent_mode=mode,
            privacy_shield=False,
            allow_paid_escalation=False,
        )
        assert cands, f"Expected candidates for mode {mode}"
        # Tier 4 paid_only must be excluded unless allow_paid_escalation=True
        assert all(c.provider_id != "anthropic" for c in cands)
        # Distinct providers only (at most 1 model per key_id)
        assert len({c.key_id for c in cands}) == len(cands)

    # Vision mode must pick a vision-capable model (vision_in)
    vision_cands = await router.select_candidates(
        user_id="user-1",
        user_keys=user_keys,
        model="auto",
        agent_mode="vision",
    )
    assert vision_cands
    assert all(c.provider_id != "openrouter-free" for c in vision_cands)

    # Deep research prefers google-ai-studio (1M context + long_context tag) or zai
    research_cands = await router.select_candidates(
        user_id="user-1",
        user_keys=user_keys,
        model="auto",
        agent_mode="deep_research",
    )
    assert research_cands[0].provider_id == "google-ai-studio"

    # Privacy shield excludes trains_on_free_data providers (google-ai-studio, openrouter-free)
    private_cands = await router.select_candidates(
        user_id="user-1",
        user_keys=user_keys,
        model="auto",
        agent_mode="general",
        privacy_shield=True,
    )
    assert private_cands
    assert all(c.zero_training_eligible for c in private_cands)
    assert {c.provider_id for c in private_cands}.issubset({"groq", "zai"})

    # Paid escalation enables Tier 4
    paid_cands = await router.select_candidates(
        user_id="user-1",
        user_keys=user_keys,
        model="claude-sonnet-4-5",
        agent_mode="coding",
        allow_paid_escalation=True,
    )
    assert paid_cands[0].provider_id == "anthropic"
    assert paid_cands[0].model_id == "claude-sonnet-4-5"


@pytest.mark.asyncio
async def test_auto_router_skips_cooldown_circuit_open_and_invalid_keys() -> None:
    catalog = get_provider_catalog_map()
    redis_stub = _FakeAsyncRedis()
    tracker = RedisProviderHealthTracker(
        redis_stub,
        default_cooldown_seconds=60,
        failure_threshold=2,
        circuit_open_seconds=45,
    )
    router = AutoRouter(catalog=catalog, health_tracker=tracker)

    user_keys = [
        UserActiveKey(key_id="k-groq", provider_id="groq", status="active"),
        UserActiveKey(
            key_id="k-google", provider_id="google-ai-studio", status="active"
        ),
        UserActiveKey(key_id="k-or", provider_id="openrouter-free", status="invalid"),
        UserActiveKey(key_id="k-zai", provider_id="zai", status="deleted"),
    ]

    initial = await router.select_candidates(
        user_id="u-cb",
        user_keys=user_keys,
        model="auto",
        agent_mode="general",
    )
    # Invalid and deleted keys never appear
    assert {c.provider_id for c in initial} == {"groq", "google-ai-studio"}
    assert initial[0].provider_id == "groq"

    # Put groq into 429 cooldown -> google-ai-studio takes over
    ttl = await tracker.record_429(user_id="u-cb", provider_id="groq", retry_after=90)
    assert ttl == 90
    assert not await tracker.is_available(user_id="u-cb", provider_id="groq")

    after_429 = await router.select_candidates(
        user_id="u-cb",
        user_keys=user_keys,
        model="auto",
        agent_mode="general",
    )
    assert [c.provider_id for c in after_429] == ["google-ai-studio"]

    # Two consecutive 5xx/timeout failures open google-ai-studio circuit breaker
    s1 = await tracker.record_failure(user_id="u-cb", provider_id="google-ai-studio")
    assert s1.state == "healthy"
    s2 = await tracker.record_failure(user_id="u-cb", provider_id="google-ai-studio")
    assert s2.state == "circuit_open"
    assert s2.retry_after_seconds == 45

    exhausted = await router.select_candidates(
        user_id="u-cb",
        user_keys=user_keys,
        model="auto",
        agent_mode="general",
    )
    assert exhausted == []

    # Redis keys/values strictly hold IDs and counters (zero secret fragments)
    assert all(k.startswith("velqora:cb:") for k in redis_stub.kv)
    await tracker.record_success(user_id="u-cb", provider_id="google-ai-studio")
    assert await tracker.is_available(user_id="u-cb", provider_id="google-ai-studio")


def test_continuation_deduplication_handles_full_suffix_and_chunked_overlap() -> None:
    prefix = "Partial tokens received "
    assert deduplicate_continuation_text(
        prefix, "Partial tokens received recovered cleanly."
    ) == ("recovered cleanly.")
    assert deduplicate_continuation_text(prefix, "received next words") == "next words"
    assert deduplicate_continuation_text(prefix, "brand new text") == "brand new text"

    dedup_full = StreamContinuationDeduplicator(prefix)
    out_full = "".join(
        dedup_full.feed(c)
        for c in ("Partial ", "tokens ", "received ", "recovered ", "cleanly.")
    )
    out_full += dedup_full.flush()
    assert out_full == "recovered cleanly."

    dedup_zero = StreamContinuationDeduplicator(prefix)
    out_zero = "".join(
        dedup_zero.feed(c) for c in ("continued ", "without ", "overlap.")
    )
    out_zero += dedup_zero.flush()
    assert out_zero == "continued without overlap."

    dedup_suffix = StreamContinuationDeduplicator(prefix)
    out_suffix = "".join(
        dedup_suffix.feed(c) for c in ("received ", "fresh ", "ending.")
    )
    out_suffix += dedup_suffix.flush()
    assert out_suffix == "fresh ending."
