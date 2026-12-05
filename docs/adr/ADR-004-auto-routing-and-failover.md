# ADR-004: Auto-Router, Redis Circuit Breakers & Mid-Stream Failover

- **Status:** `Accepted — Sprint 2 Part B`
- **Track Owners:** Track 2 (Gateway, Routing & Agents) + Track 1 (Security & Vault)
- **Deciders:** Engineering Architecture Review
- **Related Specs:** [ARCHITECTURE.md](../ARCHITECTURE.md), [API_CONTRACTS.md](../API_CONTRACTS.md), [OpenAPI v1](../openapi/v1.yaml)

---

## 1. Context

VELQORA eliminates operator LLM token burn by routing chat requests exclusively through user-owned Bring-Your-Own-Key (BYOK) credentials across Tier 1–4 providers. Free and community tier providers enforce volatile RPM, TPM, RPD, and concurrency limits, experience transient `5xx` outages, emit mid-stream SSE errors, and reject revoked credentials (`401`/`403`).

Sprint 2 Part A established `EgressGuard`, key-to-host binding, and normalized provider adapters (`OpenAICompatAdapter`, `GeminiAdapter`, `AnthropicAdapter`). Sprint 2 Part B introduces:

1. **Intelligent Auto-Routing (`AutoRouter`)** across VELQORA's 8 specialized agent modes and Tiers 1–4.
2. **Distributed Redis Health & Circuit-Breaker Tracking (`ProviderHealthTracker`)**.
3. **Bounded Pre-Token Failover & Mid-Stream Interruption Recovery (`ChatGatewayExecutor`)**.
4. **2-of-3 Mandatory Starter (Tier 1) Workspace Gate** on `POST /v1/chat/completions`.
5. **Immutable Zone 4 `use` Audit Logging (`POST /internal/v1/keys/record-use`)**.

---

## 2. Decision Details

### 2.1 Eight Specialized Agent Mode Profiles

`AutoRouter` maps `agent_mode` (and documented aliases) to deterministic capability requirements, minimum context windows, preferred provider affinities, and scoring weights:

| Agent Mode | Required Capabilities | Preferred Capabilities | Min Context | Optimization Focus |
| :--- | :--- | :--- | ---: | :--- |
| `general` | `text` | `tool_calling` | 32,000 | Balanced responsiveness & reliability |
| `coding` | `text`, `coding` | `tool_calling`, `long_context` | 128,000 | Code accuracy & tool calling |
| `deep_research` | `text`, `long_context` | `long_context`, `tool_calling` | 200,000 | Long context window fit (graceful fallback to `text` if no healthy `long_context` key exists) |
| `data_analyst` | `text`, `coding` | `tool_calling`, `long_context` | 128,000 | Structured reasoning & schema fidelity |
| `vision` | `text`, `vision_in` | `long_context`, `tool_calling` | 128,000 | Multimodal image understanding |
| `image_studio` | `text` | `tool_calling` | 32,000 | Prompt enhancement & fast orchestration |
| `voice_studio` | `text` | `tool_calling` | 32,000 | Low-latency TTFT (`speed_weight=0.35`) |
| `council` | `text` | `coding`, `long_context`, `tool_calling` | 128,000 | Diverse high-capability reasoning models |

### 2.2 4-Stage Auto-Router Algorithm

1. **Stage 1 — Task Profiling:** Normalize `agent_mode`, resolve explicit `model` vs `"auto"`, estimate prompt tokens, and read `privacy_shield` / `allow_paid_escalation` flags.
2. **Stage 2 — Eligibility Filtering:**
   - Retain only keys with `status == "active"` (strictly exclude `invalid` and `deleted` keys).
   - Exclude Tier 4 `paid_only` providers unless `allow_paid_escalation == true`.
   - When `privacy_shield == true`, strictly exclude providers where `privacy_and_terms.zero_training_eligible != true` (e.g., `google-ai-studio`, `openrouter-free`).
   - Query `ProviderHealthTracker` and exclude providers currently in `COOLING_DOWN` or `CIRCUIT_OPEN` states for that `user_id`.
   - Filter candidate chat models (`"text"` capability and `default_enabled == true`) against mode capability and context-window criteria.
3. **Stage 3 — Weighted Scoring & Distinct-Provider Ranking:**
   Score each eligible candidate using:
   $$\text{Score} = (0.45 \times \text{TaskFit}) + (0.25 \times \text{QuotaHeadroom}) + (0.20 \times \text{SpeedScore}) + (0.10 \times \text{ReliabilityRate})$$
   Select the top-scoring chat model per distinct `(provider_id, key_id)` with deterministic tie-breaking `(tier_rank, provider_id, model_id, key_id)` so every failover hop switches to a genuinely independent upstream provider/key.
4. **Stage 4 — Execution Transparency:** Emit non-sensitive `velqora.meta` (provider ID, model ID, tier, agent mode, failover count, mid-stream recovery flag, sanitized failover reasons) in both JSON responses and SSE streams (`event: velqora.meta`).

### 2.3 Redis Circuit Breaker & Cooldown State Machine

- **Rate Limit (`429`):** Records `velqora:cb:cooldown:{user_id}:{provider_id}` with TTL equal to upstream `Retry-After` (clamped `[1, 86400]`s) or default `60s`.
- **Transient Fault (`5xx` / Timeout / Stream Drop):** Increments `velqora:cb:failures:{user_id}:{provider_id}` within a sliding failure window (`120s`). Upon reaching `circuit_breaker_failure_threshold` (`3`), transitions to `CIRCUIT_OPEN` by setting `velqora:cb:open:{user_id}:{provider_id}` with TTL `60s`.
- **Recovery / Auth Failure:** Successful calls clear failure counters and open-circuit keys. HTTP `401`/`403` never enters Redis cooldown; instead, Zone 3 invokes Zone 4 `POST /internal/v1/keys/record-use` with `mark_invalid=true` so `vault.key_metadata.status` becomes `'invalid'` across all replicas.
- **Zero-Secret Redis Invariant:** Redis keys and values store strictly `{user_id}`, `{provider_id}`, integer counters, and TTLs—never API key plaintext, hashes, fingerprints, prompts, or responses.

### 2.4 Bounded Failover & Mid-Stream Interruption Recovery

- **Bounded Attempt Budget:** Up to `3` distinct provider/key attempts per request (`chat_max_failover_attempts = 3`) to prevent cascading latency amplification.
- **Pre-Token Stream Guard:** On `stream=true`, `ChatGatewayExecutor.start_stream()` reads the first chunk *before* committing HTTP `200` `StreamingResponse`. If an upstream candidate returns `429`, `401`/`403`, `5xx`, or times out pre-token, the executor rotates to candidate `#2 -> #3`. If all attempts fail pre-token, the API returns a clean HTTP `429` or `503` JSON error (`ALL_PROVIDERS_RATE_LIMITED` or `ALL_PROVIDERS_UNAVAILABLE`) with zero raw secrets or upstream stack traces.
- **Post-Token Continuation & Zero-Duplication Guarantee:** If a stream errors *after* partial text (`emitted_prefix`) has already been flushed to the client, the executor promotes the next healthy candidate with a continuation prompt carrying `emitted_prefix` and passes continuation deltas through `StreamContinuationDeduplicator`, stripping any repeated leading overlap with `emitted_prefix` before emitting an updated `event: velqora.meta` (`recovered_midstream=true`), continuation chunks, and `data: [DONE]`.

### 2.5 2-of-3 Tier 1 Workspace Gate & Audit Boundary

- `POST /v1/chat/completions` requires an MFA-verified session (plus Origin + double-submit CSRF validation for browser sessions), passes per-user and per-IP Redis rate limits, and enforces `>= 2` distinct active Tier 1 keys (`google-ai-studio`, `groq`, `openrouter-free`). Users with `< 2` Tier 1 keys receive `403` with `error.code == "onboarding_incomplete"`.
- Zone 3 (`api/`) remains SELECT-only on `vault.key_metadata` and has zero write access to `vault.key_audit_log`. Every provider attempt records an immutable `event='use'` audit row via Zone 4 `POST /internal/v1/keys/record-use` (`scope="use"`).

---

## 3. Consequences

- **Positive:** Eliminates single-provider rate-limit dead ends, avoids duplicating already-streamed tokens on mid-stream drops, enforces privacy policies declaratively via signed `registry/models.json`, and keeps Zone 3 / Zone 4 trust boundaries intact.
- **Trade-offs:** Continuation prompts during mid-stream recovery incur prompt-token overhead proportional to `emitted_prefix`, and in-memory health tracker fallback is used strictly in `local`/`test` when Redis is unconfigured.
