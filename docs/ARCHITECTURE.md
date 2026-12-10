# VELQORA — System Architecture Specification

> **Document Owner:** Track 1 (Security & Infra) + Track 2 (Gateway & Agents)
> **Source of Truth:** `docs/reference/VELQORA-Master-Architecture-and-Sprint-Roadmap.pdf`

---

## 1. Five Strict Trust Zones

VELQORA is segmented into five strict trust zones so a compromise in any single layer cannot expose user API keys or cross-tenant data:

```mermaid
flowchart TB
  subgraph Z1["Zone 1: Public Web & Edge (web/)"]
    Browser["User Browser / Mobile"] --> CDN["WAF / CDN + Turnstile"]
    CDN --> NextJS["Next.js 15 App (CSP, CSRF, httpOnly Session Cookies)"]
  end

  subgraph Z2["Zone 2: Untrusted Artifact Origin"]
    Iframe["usercontent.<domain> Sandboxed iframe (No Cookies / No Parent DOM)"]
  end

  subgraph Z3["Zone 3: Core Application & Gateway (api/)"]
    Gateway["FastAPI Gateway + LangGraph Agents + Auto Mode Router"]
    Redis[("Redis: RPM/RPD Buckets, Cooldowns, Job Queues")]
    PGApp[("Neon PostgreSQL (app schema + pgvector + RLS)")]
    R2[("Cloudflare R2 (Private Buckets + Quarantine)")]
  end

  subgraph Z4["Zone 4: Isolated Key Broker (key-broker/)"]
    Broker["Internal-Only Key Broker (No Public Ingress, RLIMIT_CORE=0)"]
    PGVault[("PostgreSQL (vault schema: Wrapped DEKs + AAD Ciphertext)")]
    KMS["Cloud KMS (Non-Exportable Root Key)"]
  end

  subgraph Z5["Zone 5: Untrusted Execution & Scanning"]
    Sandbox["gVisor / Firecracker Sandbox (--network=none, Read-Only FS)"]
    ClamAV["Isolated ClamAV Malware Scanner"]
  end

  Browser -->|"HTTPS"| NextJS
  Browser -->|"Isolated Preview"| Iframe
  NextJS -->|"Session + CSRF + SSE"| Gateway
  Gateway --> Redis
  Gateway --> PGApp
  Gateway --> R2
  Gateway -->|"Internal vault_net (mTLS/HMAC Token, Single Unwrap)"| Broker
  Broker --> PGVault
  Broker -->|"IAM Wrap/Unwrap"| KMS
  Gateway -->|"Job Dispatch (Zero Secrets)"| Sandbox
  R2 -->|"Quarantine Scan"| ClamAV
  Gateway -->|"Key-to-Host + Egress Allowlist"| Providers["External AI Providers (Tiers 1-4 & Overflow)"]
```

---

## 2. End-to-End Request Lifecycle (Chat & Auto Mode)

```mermaid
sequenceDiagram
  autonumber
  participant U as Browser (Zone 1)
  participant A as FastAPI Gateway (Zone 3)
  participant R as Redis Circuit Breaker
  participant K as Key Broker (Zone 4)
  participant P as Upstream AI Provider

  U->>A: POST /v1/threads/{id}/messages (Cookie + CSRF)
  A->>A: Stage 1: Profile task (agent tags, tokens, attachments, Privacy Shield)
  A->>R: Check user key cooldown/exhaustion state
  A->>A: Stage 2 & 3: Eligibility Filter + Weighted Auto Mode Scoring
  A->>K: POST /internal/unwrap (user_id, provider_id, key_id)
  K->>K: Verify KMS DEK + AES-256-GCM AAD + Decrypt-rate check
  K-->>A: Ephemeral plaintext key (in-memory only, 1 call)
  A->>A: Assert Key-to-Host binding & egress allowlist
  A->>P: Outbound HTTPS streaming request (TTFT timeout 15s / 35s Z.ai)
  alt Pre-Stream Failure (429 / 5xx / 401 / Timeout)
    P-->>A: Error before first token
    A->>R: Transition state (COOLING_DOWN / EXHAUSTED / INVALID)
    A->>A: Promote Candidate #2 -> #3 (up to max hops) & emit failover event
  else Stream Success
    P-->>A: SSE tokens
    A-->>U: SSE route_meta + token chunks + done
  else Mid-Stream Interruption
    P--xA: Connection drop / mid-stream error after N tokens
    A->>A: Persist partial message (status="interrupted", provider_error_code)
    A-->>U: SSE interrupted event (preserves partial tokens + recovery buttons)
  end
```

---

## 3. Auto Mode — 4-Stage Routing Algorithm

1. **Stage 1 — Task Profiling:** Inspect active agent required capability tags, estimated prompt token count, attachment modalities (`vision_in`, audio, tabular, documents), and user `privacy_shield` toggle.
2. **Stage 2 — Eligibility Filtering:** Filter user's healthy keys against signed `registry/models.json`:
   - Must satisfy **all** required capability tags.
   - When **Privacy Shield** is ON, strictly exclude training-enabled free endpoints (e.g., Google AI Studio outside EEA/UK/CH) and route exclusively to zero-training providers (Groq, Cloudflare, Z.ai, or Paid keys).
   - Exclude models/keys in Redis `COOLING_DOWN`, `EXHAUSTED`, or `INVALID` states.
   - Exclude Tier 4 Paid keys unless **Allow Paid Escalation** is explicitly enabled.
3. **Stage 3 — Weighted Scoring:** Rank eligible candidates using:

   $$\text{Score} = (0.45 \times \text{TaskFit}) + (0.25 \times \text{QuotaHeadroom}) + (0.20 \times \text{SpeedScore}) + (0.10 \times \text{ReliabilityRate})$$

4. **Stage 4 — Execution Transparency:** Emit an SSE `route_meta` event rendered as a UI metadata pill on every response:
   `Auto -> Groq / gpt-oss-120b • 1.1s • Free • Zero-Training`.

---

## 4. Redis Circuit Breaker & Pre-Stream Failover

```mermaid
stateDiagram-v2
  [*] --> HEALTHY
  HEALTHY --> COOLING_DOWN: HTTP 429 (RPM/TPM) -> TTL Retry-After or 60s
  HEALTHY --> EXHAUSTED: HTTP 429 (RPD/Neurons) -> TTL until UTC/PT reset
  HEALTHY --> INVALID: HTTP 401/403 -> Zero retry loops + Settings warning badge
  COOLING_DOWN --> HEALTHY: Cooldown TTL expires
  EXHAUSTED --> HEALTHY: Daily quota reset boundary reached
  INVALID --> HEALTHY: User replaces/re-verifies key in Key Vault
```

- **Failure Triggers:** HTTP `429`, `5xx`, `401`/`403`, connect/TTFT timeouts (`15s` standard, `35s` for Z.ai), or provider-specific error JSON payloads embedded inside HTTP `200` streams (e.g., OpenRouter SSE error frames).
- **Pre-Stream Transparent Rerouting:** If failure occurs before the first token reaches the client, the Gateway promotes `Candidate #2 -> Candidate #3` (up to agent `max_hops`), records the failover metric, and emits an SSE `failover` event shown as a non-blocking toast.

---

## 5. Defined Mid-Stream Failure Recovery

If an upstream provider drops the stream or emits an error *after* partial tokens have already streamed:

1. **Preserve Partial Output:** Never discard streamed tokens. Persist the partial assistant message with `status = "interrupted"` and `provider_error_code`.
2. **Inline Recovery Banner:** Emit an SSE `interrupted` event so the UI renders an explicit banner below the partial text (e.g., *"Stream interrupted by OpenRouter timeout at 640 tokens"*).
3. **One-Click Recovery Actions:**
   - **Continue with Another Model:** Calls `POST /v1/messages/{message_id}/continue`, sending the conversation + partial output to the next healthy failover candidate with a seamless continuation prompt.
   - **Retry from Scratch:** Re-runs the original user prompt on the next healthy candidate.

---

## 6. Strict Compatibility Guard & Virtual `/v1` Gateway

- **Manual Mode Guard:** Manual model pickers disable incompatible models with explanatory tooltips. If a user forces an incompatible model (e.g., text-only LLM in Image Studio or non-vision model with an image attachment), the Gateway rejects execution **before** any external HTTP call with structured `422 INCOMPATIBLE_MODEL` metadata listing missing capabilities and compatible alternatives.
- **Virtual Developer Gateway (`/v1/chat/completions`, `/v1/models`):** Accepts scoped Hub Virtual API Keys (`Authorization: Bearer uah_<scoped-token>`) minted via step-up re-auth (`POST /v1/virtual-keys`, hash-only SHA-256 storage in `app.virtual_api_keys` with `FORCE ROW LEVEL SECURITY` and `broker_role` denial, one-time display, per-key Redis RPM limits, scope & `allowed_agent_modes` enforcement, and immediate revocation) so external IDEs, CLI tools, and scripts inherit VELQORA's Auto Mode routing, failover, Zero-Burn Paid Escalation guard, and Privacy Shield protections.
- **Zero-Burn Paid Escalation Guard & Routing Preferences (`GET/PATCH /v1/settings/routing`, `app.user_preferences`):** Auto Mode (`model="auto"`) strictly excludes Tier 4 paid providers (Anthropic, OpenAI, DeepSeek Official, Paid Gemini, OpenRouter Paid) unless the user has explicitly opted in via `allow_paid_escalation = true` on their account preferences (`FORCE ROW LEVEL SECURITY`, default `false`). When opted in, Tier 4 providers act strictly as the final fallback after free Tier 1–3 candidates are exhausted/cooling down and are tagged `paid_escalation: true` in `velqora_meta`; explicit manual selection of a Tier 4 model remains permitted directly. Both `api/` and `key-broker/` redaction modules scrub `uah_[A-Za-z0-9_-]+` tokens.

---

## 7. Observability, Egress Guardrails, Adapters & Recovery Objectives

- **Sprint 6 Web Operations:** The Next.js workspace provides a one-time virtual-key creation flow, user quota and Tier 4 opt-in settings, an in-app and public provider-status surface, and an ops-only telemetry dashboard. The browser calls only the OpenAPI-backed gateway client; session cookies remain `httpOnly`, CSRF and re-auth grants remain in memory, and freshly minted virtual tokens are not written to browser storage.
- **Provider Incident Boundary:** Public and workspace status surfaces label upstream provider health separately from overall Hub health. Provider `degraded` or `outage` states produce a dismissible notice without blocking workspace interactions. The operations view relies on API authorization and handles `403` as an access-restricted state.

- **Outbound Egress Guard & Key-to-Host Binding (`api/app/gateway/`):** Every outbound Gateway HTTP call passes through `EgressGuard` (`api/app/gateway/egress.py`), which enforces HTTPS-only transport, exact `provider_id -> hostname` binding against `registry/models.json` and `registry/egress-allowlist.json` (plus explicit blocking of retired providers), DNS resolution blocking private/loopback/link-local (`169.254.169.254`)/CGNAT/non-public IPs prior to connect, `follow_redirects=False` (`3xx` rejected as `EgressViolationError`), strict connect/read/total timeouts, and ephemeral `SecretStr` key wrappers (`api/app/gateway/secrets.py`). Unified provider adapters (`api/app/gateway/adapters/`) cover OpenAI-compatible, Google Gemini (`generateContent`/`streamGenerateContent`), and Anthropic (`/v1/messages`) non-streaming and SSE streaming flows with normalized error taxonomy (`ProviderAuthError`, `ProviderRateLimitError`, `ProviderTimeoutError`, `ProviderUpstreamError`).
- **Zone 1 Web Security, Onboarding & Persistent Streaming Chat Workspace (`web/`):** Next.js 15 App Router enforces per-request nonce-based CSP (`web/src/middleware.ts`, zero `unsafe-inline` scripts, Cloudflare Turnstile allowlisted, `frame-ancestors 'none'`). The OpenAPI-aligned client (`web/src/lib/api/client.ts`) and SSE stream parser (`web/src/lib/api/sse-stream.ts`) use `credentials: "include"` for `httpOnly` `__Host-` session cookies, keep CSRF and step-up re-auth tokens strictly in memory (zero `localStorage`/`sessionStorage`), automatically retry interrupted actions once via the global Step-Up Re-Auth Modal, gate `/workspace` until >= 2 of 3 Mandatory Starter (Tier 1) keys are active, render the typed-config Hub Power Meter and unlocked 8-agent streaming chat workspace (`ThreadSidebar` folder/thread CRUD + debounced `?q=` search, `< 1 / N >` sibling branch navigation & edit-and-branch, Manual Mode picker with persistent provider-term badges and disabled incompatible model tooltips, General Chat inline studio delegation / missing-key cards, defined mid-stream interruption recovery banner with Continue & Retry-from-Scratch actions, Coding Agent unified/side-by-side diff viewer + Zone 2 artifact preview staging hook, and non-sensitive `velqora.meta` routing/failover pills), and emit cookieless/no-op-default funnel events (`docs/ONBOARDING_ANALYTICS.md`).
- **Zone 1 Power Agents UI (`web/src/components/studios/DeepResearchStudio.tsx`, `DataAnalystStudio.tsx`, `CouncilStudio.tsx`, `web/src/lib/power-agents.ts`):** Dedicated workspace routes (`/workspace/studios/research`, `/workspace/studios/data`, `/workspace/studios/council`) and `StudioNavTabs` extend the unlocked `WorkspaceGate` with strictly OpenAPI-aligned Gateway calls (`credentials: "include"`, in-memory `X-CSRF-Token`, zero browser Python/formula execution, zero Web Storage key/token writes). `DeepResearchStudio` provides ClamAV-polled PDF/DOCX/TXT ingestion, document scoping, interactive `[1]` page-citation pills with excerpt drawers, and a responsive Multi-Document Comparison Table; `DataAnalystStudio` renders schema column/null profiles, `Isolated Zone 5 Sandbox · XX ms` telemetry, accessible bar/series charts (zero `dangerouslySetInnerHTML`), and short-lived signed `cleaned.xlsx` downloads; `CouncilStudio` displays eligible distinct-provider readiness, a highlighted 4th Judge Consensus Synthesis card, and 3 side-by-side (mobile-stacked) panelist cards with partial-failure tolerance; `IntentRedirectionCard` deep-links General Chat `data_analysis`, `deep_research`, and `council` delegations directly to each studio.
- **Zone 1 Multimodal Studios UI & Content Takedown (`web/src/components/studios/`, `web/src/lib/studios.ts`, `web/src/app/workspace/studios/*`):** Dedicated workspace routes (`/workspace/studios/image`, `/workspace/studios/voice`, `/workspace/studios/video`) and accessible `StudioNavTabs` extend the unlocked `WorkspaceGate` with strictly OpenAPI-aligned Gateway calls (`credentials: "include"`, in-memory `X-CSRF-Token`, zero direct R2/provider browser calls). `ImageStudio` provides LLM Prompt Enhancer, aspect/style/model controls with disabled incompatible models, private R2 gallery with signed downloads, variations, and `ReportTakedownModal`; `VoiceStudio` provides ClamAV-polled STT upload (`Scanning file...` → `Verified Clean` / `Blocked: Malware detected`) with copyable transcript/summary/action items and English/Indic multilingual TTS (`mp3`/`wav`); `VideoStudio` enforces the Alibaba Cloud Free-Quota Terms modal (`acknowledge_free_quota_terms=true`), idempotent async job polling (`Queued` → `Generating` → `Ready`/`Timed Out`/`Failed`), and the 4-frame Storyboard Fallback grid; `IntentRedirectionCard` deep-links General Chat delegations directly to each studio.
- **Zone 2 Separate-Origin Sandboxed Artifact Viewer (`web/src/app/artifact-viewer/`, `web/src/components/workspace/ArtifactPreviewDrawer.tsx`, `web/src/lib/artifacts/`):** AI-generated HTML/CSS/JS, React/JSX, and Mermaid previews render strictly on an isolated origin (`NEXT_PUBLIC_ARTIFACT_ORIGIN`, e.g., `http://127.0.0.1:3001` in local/CI and `https://usercontent.<domain>` in staging/prod) inside `<iframe sandbox="allow-scripts" referrerPolicy="no-referrer">` with **zero** `allow-same-origin`, `allow-top-navigation`, `allow-forms`, or `allow-popups`. Middleware (`web/src/middleware.ts`) blocks all non-`/artifact-viewer` routes on the artifact host with `404` and emits hardened headers (`Content-Security-Policy: default-src 'none'; connect-src 'none'; form-action 'none'; base-uri 'none'; object-src 'none'; frame-ancestors <NEXT_PUBLIC_APP_ORIGIN>`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`). The `postMessage` bridge (`velqora:artifact-ready`, `velqora:render-artifact`, `velqora:artifact-resized`, `velqora:artifact-error`) validates `event.origin` / `event.source` strictly and transmits only untrusted artifact code, theme, and an ephemeral `artifactId` (zero API keys or session tokens).
- **Private Cloudflare R2 Storage & ClamAV Quarantine Pipeline (`api/app/storage/`, `api/app/workers/clamav_scanner.py`, `api/app/routes/media.py`):** Alembic migration `20261205_0004` creates `app.media_assets` and `app.content_reports` with `web_role` CRUD grants, explicit `REVOKE ALL` for `broker_role`, and `FORCE ROW LEVEL SECURITY` keyed on `app.current_user_id`. Every upload passes strict magic-byte, extension, MIME, and byte-cap validation (`validate_upload_bytes` — blocking executables, HTML/SVG scripts in image slots, and MIME spoofing before touching R2), lands in `quarantine/{user_id}/{asset_id}/...`, and enqueues a zero-secret job on Redis `velqora:queue:clamav_scan`. `ClamAVScannerWorker` (speaking `clamd` TCP `zINSTREAM` or deterministic EICAR `MockClamAVClient`) promotes clean files to `users/{user_id}/{asset_id}/...` or immediately deletes infected objects and writes a security audit event. Download URLs (`GET /v1/media/{asset_id}/download-url`) clamp TTL strictly to `<= 900s` and refuse unscanned (`409`), infected (`422`), or deleted (`410`) assets; `POST /v1/media/{asset_id}/report` supports immediate rapid R2 takedown.
- **Independent Side-Channel Redaction (`api/` & `key-broker/`):** Both Trust Zone 3 (`api/app/core/redaction.py`) and Trust Zone 4 (`key-broker/app/core/redaction.py`) maintain independent secret-redaction modules with zero shared runtime imports across service boundaries, verified against shared test vectors (`tests/security/redaction_vectors.json`). Redaction is wired into `RequestLoggingMiddleware` (request/response bodies are never logged by default), `RedactingJsonFormatter` (`show_locals=False` / `capture_locals=False`), Uvicorn access/error log formatters, and Sentry `before_send` hooks (stripping frame `vars`).
- **Rate-Limited Key Verification (`POST /v1/keys/{key_id}/test`):** Enforces session + CSRF/Origin checks, tenant ownership (`404` on missing or foreign `key_id`), per-user and per-IP Redis rate limits (`429` + `Retry-After`), ephemeral `BrokerClient` unwrap + `ProviderTester` check (routed to `mock-server` in `local`/`test`), zeroing of plaintext buffers in `finally:`, and Zone 4 `POST /internal/v1/keys/record-test` audit logging (`event='test'`, marking metadata `status='invalid'` on `401`/`403`).
- **Auto-Router, Redis Circuit Breakers & Bounded Failover (`POST /v1/chat/completions`):** `AutoRouter` scores eligible active keys across 8 agent modes and Tiers 1–4 while enforcing `privacy_shield`, `allow_paid_escalation`, and Redis cooldown/circuit-open exclusions (`ProviderHealthTracker`). `ChatGatewayExecutor` enforces a 2-of-3 Tier 1 workspace gate (`403 onboarding_incomplete`), runs the pre-socket Hard Execution Guard (`ModelCompatibilityError` `422 INCOMPATIBLE_MODEL`), executes up to 3 distinct provider/key attempts pre-token before committing HTTP `200` `text/event-stream`, records immutable Zone 4 `event='use'` audit events (`POST /internal/v1/keys/record-use`, marking `status='invalid'` on `401`/`403`), emits `velqora.meta` telemetry enriched with `provider_terms` and General Chat `delegation` cards (zero secrets), and performs seamless post-token continuation recovery with `StreamContinuationDeduplicator`.
- **Persistent Chat History, Branching, FTS & Intent Redirection (`api/app/db/chat_repository.py`, `api/app/routes/conversations.py`, `api/app/gateway/intent.py`):** Alembic migration `20261205_0003` provisions `app.chat_folders`, expands `app.chat_threads`, and creates `app.chat_messages` (with `parent_message_id` tree pointers, GIN full-text search indexes on titles/content, `web_role` CRUD grants, explicit `REVOKE ALL` for `broker_role`, and `FORCE ROW LEVEL SECURITY` keyed on `app.current_user_id`). Every query applies both explicit `WHERE user_id = :uid` predicates and RLS, sanitizes `metadata_json` before storage, persists interrupted partial streams (`status="interrupted"`, `provider_error_code`) with continuation support, and runs the deterministic sub-150ms zero-network `IntentClassifier` in `general` mode.
- **Telemetry, Distributed Tracing, Quota/Ops APIs & Scheduled Provider Canary (`api/app/telemetry/`, `api/app/workers/canary.py`, `api/app/routes/status.py`, `tests/load/`):** Structured JSON logs (auto-redacted), W3C `traceparent` + `X-Request-Id` context propagation across `api/` (`RequestLoggingMiddleware` -> `BrokerClient` child span) and `key-broker/`, thread-safe `MetricsRegistry` (`velqora_ttft_ms` p50/p95 histogram, `velqora_tokens_per_sec`, `velqora_failover_total` & `velqora_failover_rate`, `velqora_provider_429_total`, `velqora_key_broker_decrypt_total`, `velqora_active_sse_streams`), secret/email-scrubbing `AlertDispatcher`, ops/admin-gated `GET /metrics` & `GET /v1/ops/telemetry` (`403` for standard users), tenant-isolated `GET /v1/quota/summary`, synthetic `ProviderCanaryRunner` (`410` -> `deprecated`, `429`/`5xx`/timeout -> `degraded`/`outage`, zero user vault keys touched) served via public `GET /v1/status`, and 50+ concurrent SSE load/soak tests (`tests/load/test_sse_load_and_soak.py`, `tests/load/sse_soak.js`).
- **Trust Zone 5 Ephemeral Data & Excel Sandbox (`infra/sandbox/Dockerfile`, `api/app/sandbox/`, `api/app/routes/agents_data.py`):** Aligned with `ADR-002`, `POST /v1/agents/data/analyze` enforces the ClamAV Quarantined Input Gate (`409` on `pending_scan`, `422` on `infected` pre-R2), profiles CSV/XLSX schema metadata safely (`profile_tabular_asset`), validates generated Python scripts via `ASTCodeValidator` (blocking `socket`, `subprocess`, `os`, `ctypes`, `eval`/`exec`, `/proc` traversal), and runs `SandboxRunner` (non-root Python 3.12 container with `--runtime=runsc` gVisor when available, `--network=none`, `--read-only`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `--memory=256m`, `--cpus=0.5`, `--pids-limit=64`, `--cap-drop=ALL`, `--security-opt=no-new-privileges`, empty env `env={}`, hard 15s timeout, plus a restricted subprocess double in `local`/`test`). Supports 1 bounded LLM repair retry and stores `cleaned.xlsx` in private R2 with a `<= 900s` signed URL.
- **3-Model Parallel Council Agent (`api/app/gateway/council.py`, `api/app/routes/agents_council.py`):** `POST /v1/agents/council/query` selects up to 3 distinct healthy text providers (`[Groq, Gemini, Z.ai]` preferred, never duplicating `provider_id` across panel slots; returns `422 insufficient_council_providers` when `< 2` distinct providers are eligible), fans out concurrently via `asyncio.gather` with per-provider timeout isolation (surviving partial provider failures), and runs a 4th Judge synthesis call on the highest-scoring healthy model.
- **Tenant-Isolated `pgvector` Deep Research RAG (`api/alembic/versions/20261209_0005_s5_pgvector_rag.py`, `api/app/db/rag_repository.py`, `api/app/rag/`, `api/app/routes/agents_research.py`):** Alembic migration `20261209_0005` enables `vector` (`pgvector`) and creates `app.rag_documents` and `app.rag_chunks` (`vector(768)` + HNSW `vector_cosine_ops` index) with `web_role` CRUD grants, explicit `REVOKE ALL` for `broker_role`, and `FORCE ROW LEVEL SECURITY` keyed on `app.current_user_id`. Document ingestion enforces the ClamAV Quarantined Input Gate (`409` on `pending_scan`, `422` on `infected` pre-R2), safe zip-bomb/XXE-guarded PDF/DOCX/TXT page parsing, overlapping page-aware chunking (~500 tokens / ~80 overlap), and `Gemini Embeddings → Jina v5 → Cohere Embed` failover with optional `Jina v2 → Cohere` reranking; `POST /v1/agents/research/query` enforces double-layer `WHERE user_id = :uid` + RLS similarity search and returns `[1]`/`[2]` page-cited synthesis or structured multi-document `comparison_matrix` outputs.
- **Multimodal Studios Router, Async Video Queue & Storyboard Fallback (`api/app/gateway/multimodal.py`, `api/app/routes/studios_*.py`, `api/app/workers/video_worker.py`):** `MultimodalStudioExecutor` enforces strict capability routing (`image_gen`, `stt`, `tts`, `video_gen`), pre-socket `422 INCOMPATIBLE_MODEL` manual-mode compatibility blocking, the Alibaba Cloud Free-Quota Guard (`403 terms_acknowledgment_required` unless `acknowledge_free_quota_terms=true`), `EgressGuard` outbound transport, ephemeral `SecretStr` key unwrapping + `finally:` buffer clearing, and Redis circuit-breaker failover across Image Studio (`enhance-prompt`, `generate`, `{asset_id}/variations`, tenant-isolated `gallery` with `<= 900s` signed URLs), Voice Studio (`stt` enforcing the Quarantined Input Gate — `409` on `pending_scan`, `422` on `infected` before touching R2 — with optional LLM `summary` + `action_items`, and English/Indic multilingual `tts` in `mp3`/`wav`), and Async Video Studio (`velqora:queue:video_jobs` with `(user_id, idempotency_key)` deduplication, bounded exponential retries `max_retries=2`, hard `max_duration_seconds` timeouts, `sweep_orphaned_video_jobs`, `cleanup_expired_media_assets`, and automatic 4-frame Image Studio **Storyboard Fallback** when no `video_gen` key is configured).
- **Async Video Queue Reliability:** Client-generated idempotency keys, bounded exponential polling retries, hard max-duration timeouts, periodic orphaned-job sweeper, and R2 TTL lifecycle expiration.
- **GDPR Data Export, Full Account Crypto-Shred Deletion & Admin Controls (`api/app/routes/account_privacy.py`, `api/app/routes/admin.py`, `api/app/core/kill_switch.py`, `key-broker/app/core/kill_switch.py`):**
  - **Self-Service GDPR Export (`POST /v1/account/export`):** Enforces session, browser CSRF, and 5-minute step-up `X-Reauth-Token` (`403 reauth_required` otherwise), assembling a deterministic in-memory ZIP (`velqora-gdpr-export.zip`) containing strictly the authenticated user's `profile.json`, `keys_metadata.json`, `conversations.json`, `documents.json`, `media_assets.json`, `virtual_keys.json`, and `audit_log.json` (fetched via `audit`-scoped Zone 4 `GET /internal/v1/users/{user_id}/audit`) with masked previews/prefixes only and zero plaintext keys, DEKs, password hashes, or session tokens.
  - **True Crypto-Shred Account Deletion (`POST /v1/account/delete`):** Requires step-up `X-Reauth-Token` and explicit `confirm_phrase == "DELETE MY ACCOUNT"`. Atomically invokes Zone 4 `BrokerClient.crypto_shred_user(user_id)` **first** to destroy the user's wrapped DEK and encrypted vault key rows (rendering any residual backups permanently unreadable and causing subsequent `unwrap_for_call` attempts to fail closed with `404`/`410`), then purges all private R2 objects (`users/{user_id}/...` and `quarantine/{user_id}/...`), cascades/deletes tenant PostgreSQL rows (chat folders/threads/messages, RAG documents/chunks, media assets, virtual keys, user account), revokes all active sessions, clears session cookies, and emits an immutable zero-PII `crypto_shred_account` audit log event.
  - **Admin Abuse Suspension & Emergency Key-Broker Kill Switch (`/v1/admin/*`):** Strictly ops/admin-gated (`is_ops` or `OPS_ADMIN_EMAILS_CSV`, returning `403` for non-admin users). `POST /v1/admin/users/{user_id}/suspend` flips `app.users.is_active = false` and revokes active sessions so both session cookies and `Authorization: Bearer uah_...` virtual keys immediately fail closed with `403 account_suspended`; `POST /v1/admin/users/{user_id}/unsuspend` restores access. `GET/POST /v1/admin/kill-switch` synchronizes global (`global_decrypt_disabled`) and per-provider (`disabled_providers`) kill-switch state across independent Zone 3 and Zone 4 Redis-backed stores (with in-memory fallback), immediately blocking `unwrap_for_call` in `key-broker/` with `503 kill_switch_active` and causing `AutoRouter` to skip disabled providers.
- **Disaster Recovery Targets & Security Disclosure Operations (`scripts/verify_restore_drill.py`, `api/app/routes/well_known.py`, `web/public/.well-known/security.txt`, `docs/SECURITY.md`, `docs/SECURITY_BREACH_RUNBOOK.md`, `docs/LAUNCH_READINESS.md`):**
  - **Restore Drill Targets:** **RPO <= 15 minutes** (Neon PostgreSQL PITR + encrypted backups) and **RTO <= 2 hours**, validated via repeatable `scripts/verify_restore_drill.py` (verifying Alembic head `20261209_0006`, `FORCE ROW LEVEL SECURITY` policies, tenant isolation counts, AES-256-GCM DEK/ciphertext AAD round-trip integrity + tamper rejection, and private R2 SHA-256 object manifest recovery in both offline CI mode and live Postgres/R2 mode).
  - **Responsible Disclosure & Incident Readiness:** Dual-origin RFC 9116 `/.well-known/security.txt` served cleanly from both `api/` (`GET /.well-known/security.txt`, `text/plain; charset=utf-8`, `Cache-Control: public, max-age=3600`) and `web/` (`web/public/.well-known/security.txt`), paired with [`docs/SECURITY.md`](SECURITY.md) (safe harbor, triage SLAs, upstream provider out-of-scope rules), [`docs/SECURITY_BREACH_RUNBOOK.md`](SECURITY_BREACH_RUNBOOK.md) (kill-switch/CMK/session rotation, 72h GDPR reporting timeline, BYOK user rotation notice), and [`docs/LAUNCH_READINESS.md`](LAUNCH_READINESS.md).
- **Sprint 7 Web Legal, Privacy & Admin Compliance UI (`web/src/app/legal/*`, `web/src/components/legal/CookieConsentBanner.tsx`, `web/src/components/settings/AccountPrivacyPanel.tsx`, `web/src/components/ops/AdminControlsPanel.tsx`, `web/src/lib/account-privacy.ts`):**
  - **Public Legal Pack & Zero-Dark-Pattern Cookie Banner:** Login-free `/legal/privacy` and `/legal/terms` routes linked globally from `AppShell` footer alongside `/status` and `/.well-known/security.txt`, paired with `CookieConsentBanner` offering equal-weight **"Essential Only"** and **"Accept All"** actions that persist strictly non-sensitive `{ essential: true, analytics }` booleans (`velqora_cookie_consent`) only upon explicit choice (never writing on mount, never storing secrets or session tokens).
  - **Account Privacy & Crypto-Shred UI (`/workspace/privacy`) & Admin Console (`/workspace/admin`):** `AccountPrivacyClient` uses `credentials: "include"`, in-memory `X-CSRF-Token`, and shared step-up `X-Reauth-Token` retries across blob downloads (`POST /v1/account/export`) and `"DELETE MY ACCOUNT"` modal confirmation (`POST /v1/account/delete`); `AdminControlsPanel` drives global/per-provider kill-switch toggles (`GET/POST /v1/admin/kill-switch`) and user suspension/unsuspension (`POST /v1/admin/users/{user_id}/suspend|unsuspend`) with an explicit `403` access-restricted state.
