# VELQORA — API Contracts & Streaming Protocol

> **Authoritative Machine Contract:** [`docs/openapi/v1.yaml`](openapi/v1.yaml) (OpenAPI 3.1.0)
> **Rule:** Update `docs/openapi/v1.yaml` FIRST before altering backend routes (`api/`) or frontend clients (`web/`).

---

## 1. Authentication, CSRF & Step-Up Re-Auth Headers

| Surface | Mechanism | Required Headers |
| :--- | :--- | :--- |
| **Web Workspace (`/v1/auth/*`, `/v1/keys*`, `/v1/chat/completions` [session], `/v1/threads/*`, `/v1/studios/*`, `/v1/files/*`)** | `__Host-velqora_session` (`httpOnly`, `Secure`, `SameSite=Lax`, `Path=/`) opaque server-side session | `Origin` / `Referer` + signed double-submit `X-CSRF-Token` (`__Host-velqora_csrf`) on state-changing requests |
| **Vault Mutations (`POST /v1/keys`, `PUT /v1/keys/{id}`, `DELETE /v1/keys/{id}`, `DELETE /v1/keys`)** | Step-up re-authentication (password, passkey assertion, or TOTP; 5-min session-bound grant) | `X-CSRF-Token` + `X-Reauth-Token` |
| **Virtual Developer Gateway (`/v1/chat/completions` [bearer], `/v1/virtual/*`)** | Scoped Hub Virtual API Key (CSRF-exempt when cookie-less with `Bearer vq_`) | `Authorization: Bearer vq_<scoped-token>` |

---

## 2. Write-Only Key Vault Guarantees

- `GET /v1/keys` reads strictly from `vault.key_metadata` (`web_role` has zero privileges on `vault_keys` / `user_deks`) and returns `key_id`, `provider_id`, `masked_preview` (`...last4`), `fingerprint` (truncated SHA-256 prefix), `status` (`active` | `invalid` | `deleted`), and `created_at`.
- `POST /v1/keys`, `PUT /v1/keys/{key_id}`, `DELETE /v1/keys/{key_id}`, and `DELETE /v1/keys` (requiring `{ "confirmation": "DELETE ALL MY KEYS" }`) call the Zone 4 Key Broker using short-lived Ed25519 service tokens (`BrokerClient`) and dispatch zero-secret email security alerts. Plaintext keys are **never** returned in any response body.

---

## 3. Chat SSE Event Protocol (`POST /v1/threads/{thread_id}/messages`)

Responses stream with `Content-Type: text/event-stream; charset=utf-8`:

| SSE `event` | Payload Fields | Purpose |
| :--- | :--- | :--- |
| `route_meta` | `provider_id`, `model_id`, `mode` (`auto`\|`manual`), `tier`, `zero_training`, `ttft_ms`, `message_id` | Drives UI transparency pill (`Auto -> Groq / gpt-oss-120b • 1.1s • Free • Zero-Training`) |
| `failover` | `from_provider`, `to_provider`, `reason_code`, `hop` | Non-blocking toast when pre-stream failover promotes Candidate #2/#3 |
| `redirect` | `target_agent`, `inline_card`, `missing_key_provider` | Sub-150ms General Chat intent delegation or Missing-Key setup prompt |
| `token` | `delta`, `index` | Incremental assistant output token |
| `interrupted` | `message_id`, `status: "interrupted"`, `provider_error_code`, `tokens_received`, `can_continue: true` | Mid-stream interruption preserving partial output + triggering Recovery Banner |
| `done` | `message_id`, `usage`, `finish_reason` | Normal stream completion |

---

## 4. Mid-Stream Recovery (`POST /v1/messages/{message_id}/continue`)

- Accepts `{ "preferred_model": null | "provider/model" }` and streams the same SSE protocol, feeding the original prompt + preserved partial assistant output to the next healthy failover candidate.

---

## 5. Structured Error Envelope & Compatibility Guard

All non-2xx JSON errors follow a uniform structure:

```json
{
  "error": {
    "code": "INCOMPATIBLE_MODEL",
    "message": "Selected model lacks required capability: image_gen.",
    "missing_capabilities": ["image_gen"],
    "compatible_models": ["cloudflare-workers-ai/@cf/black-forest-labs/flux-1-schnell"],
    "auto_mode_available": true,
    "request_id": "req_01J..."
  }
}
```

---

## 6. Zone 4 Internal Key Broker API (`/internal/v1/*`)

Never exposed publicly (`vault_net` only). Every request from `api/` carries `Authorization: Bearer <EdDSA-JWT>` signed with Ed25519 (`aud="key-broker"`, `sub="api"`, `exp - iat <= 60s`, unique `jti` checked against Redis replay cache, and endpoint-specific `scope`):

| Endpoint | Required Scope | Purpose |
| :--- | :--- | :--- |
| `POST /internal/v1/keys/store` | `store` | Generates per-user DEK (if absent), encrypts key with AES-256-GCM + length-prefixed AAD, returns `key_id`, `masked_preview`, `fingerprint`, `key_version`, `dek_version` |
| `POST /internal/v1/keys/replace` | `replace` | Re-encrypts existing `key_id` with a fresh 96-bit nonce and updates masked metadata |
| `POST /internal/v1/keys/unwrap-for-call` | `unwrap` | Verifies stored `provider_id` BEFORE decrypt, checks sliding-window decrypt rate, lazily re-wraps older DEKs, returns plaintext for one outbound HTTP call only |
| `POST /internal/v1/keys/record-test` | `test` | Writes a `test` event to `vault.key_audit_log` (zero key material) and marks `vault.key_metadata.status = 'invalid'` when upstream returns `401`/`403` |
| `POST /internal/v1/keys/record-use` | `use` | Writes a `use` event to `vault.key_audit_log` (zero key material) and marks `vault.key_metadata.status = 'invalid'` when chat failover encounters `401`/`403` |
| `POST /internal/v1/keys/delete` | `delete` | Deletes `vault_keys` row, marks `key_metadata.status = 'deleted'`, writes immutable audit entry |
| `POST /internal/v1/users/{user_id}/shred` | `shred` | Atomically destroys `wrapped_dek`, deletes all `vault_keys`, marks metadata `deleted`, logs `'shred'` |

---

## 7. Rate-Limited Key Verification (`POST /v1/keys/{key_id}/test`)

- **Auth & CSRF:** Requires authenticated MFA-verified `__Host-velqora_session` cookie plus valid `Origin`/`Referer` and signed double-submit `X-CSRF-Token`.
- **Ownership:** Returns `404` if `key_id` does not exist or belongs to a different user.
- **Rate Limiting:** Enforces strict per-user AND per-IP Redis sliding-window limits, returning `429` with `Retry-After` header on exhaustion.
- **Normalized Response (`200 OK`):** Returns strictly `{ "outcome": "ok|invalid|rate_limited|provider_error|timeout", "message": "<concise plain English>" }`. Raw upstream provider response bodies and plaintext key material are never returned.

---

## 8. Web OpenAPI Client Alignment (`web/src/lib/api/`)

- `web/src/lib/api/types.ts`, `web/src/lib/api/sse-stream.ts`, and `web/src/lib/api/client.ts` consume strictly the endpoints defined in `docs/openapi/v1.yaml` (`GET /v1/keys*`, `GET /v1/models`, `GET/POST/PATCH/DELETE /v1/folders`, `GET/POST/PATCH/DELETE /v1/threads`, `POST /v1/threads/{thread_id}/messages/{message_id}/branch`, and streaming `POST /v1/chat/completions` via `fetch` + `ReadableStream` + `AbortController`).
- All state-changing browser calls attach `X-CSRF-Token` from memory / `__Host-velqora_csrf` cookie and use `credentials: "include"`.
- Protected key mutations (`POST /v1/keys`, `PUT /v1/keys/{key_id}`, `DELETE /v1/keys/{key_id}`, `DELETE /v1/keys`) attach `X-Reauth-Token` and automatically invoke the global Step-Up Re-Auth Modal to retry once on `403`.
- Assistant responses surface non-sensitive `velqora.meta` routing & failover notices via display names only (zero masked previews, fingerprints, or raw keys in chat telemetry), and zero browser requests ever contact third-party AI providers directly.
- **Web Power Agents Client (`web/src/lib/power-agents.ts`):** Consumes strictly `/v1/media/upload`, `/v1/media/{asset_id}`, `/v1/agents/research/documents*`, `/v1/agents/research/query`, `/v1/agents/data/analyze`, and `/v1/agents/council/query` with `credentials: "include"` and in-memory `X-CSRF-Token`, downloading `cleaned.xlsx` exclusively via short-lived signed R2 URLs (`<= 900s`).
- **Web Multimodal Studios Client (`web/src/lib/studios.ts`):** Consumes strictly `/v1/media/upload` (multipart `FormData`), `/v1/media/{asset_id}`, `/v1/media/{asset_id}/download-url`, `/v1/media/{asset_id}/report`, `/v1/studios/image/*`, `/v1/studios/voice/*`, and `/v1/studios/video/jobs*` with `credentials: "include"`, in-memory `X-CSRF-Token`, and fresh per-submit `Idempotency-Key` headers.
- **Trust Zone 2 Artifact `postMessage` Contract (`/artifact-viewer` on `NEXT_PUBLIC_ARTIFACT_ORIGIN`):** `ArtifactPreviewDrawer` embeds `<iframe sandbox="allow-scripts" referrerPolicy="no-referrer">` (never `allow-same-origin`) and exchanges strictly origin/source-verified messages (`velqora:artifact-ready`, `velqora:render-artifact` with `{ artifactId, kind: "html"|"react"|"mermaid", code, theme }`, `velqora:artifact-resized`, `velqora:artifact-error`) with zero API keys, session cookies, or tokens ever transmitted across the frame boundary.

---

## 9. Model & Provider Catalog (`GET /v1/models`)

- **Public & Authenticated Enrichment:** Returns the validated catalog from `registry/models.json` (`catalog_version`, `schema_version`, `providers`, `models` with tiers, capabilities, context limits, and privacy/terms badges). When called with a valid `__Host-velqora_session` cookie, enriches each provider/model with non-secret `user_has_key` (`boolean`) and `user_key_status` (`active | invalid | none`) read exclusively from `vault.key_metadata`.

---

## 10. Auto-Routed Chat Completions Gateway (`POST /v1/chat/completions`)

- **Auth, CSRF & Rate Limits:** Enforces MFA-verified session (`Origin`/`Referer` + signed double-submit `X-CSRF-Token` for browser requests; cookie-less `Bearer vq_` Virtual Gateway requests bypass CSRF), plus per-user and per-IP Redis sliding-window rate limits (`429` + `Retry-After`).
- **2-of-3 Tier 1 Workspace Gate:** Requires `>= 2` distinct active Mandatory Starter (Tier 1: `google-ai-studio`, `groq`, `openrouter-free`) keys before executing completions; returns `403` with `error.code == "onboarding_incomplete"` otherwise.
- **Auto Mode & Streaming Failover:** Selects ranked candidates across VELQORA's 8 agent modes (`general`, `coding`, `deep_research`, `data_analyst`, `vision`, `image_studio`, `voice_studio`, `council`), respects `privacy_shield`, `allow_paid_escalation`, and Redis cooldown/circuit-breaker exclusions, executes bounded failover (max 3 attempts), emits non-sensitive `event: velqora.meta` (and `velqora_meta` JSON field + `X-Velqora-*` headers), records immutable Zone 4 `use` audit logs, and recovers mid-stream interruptions via continuation prompts with prefix-overlap deduplication before `data: [DONE]`.
- **Provider-Term Badges & Hard Execution Guard:** Both `GET /v1/models` and `POST /v1/chat/completions` expose normalized `provider_terms` (`training_policy`, `commercial_ok`, `prototyping_only`, `quota_note`, `ui_badge`) derived from `registry/models.json`. Selecting an explicit model that lacks required capabilities for the requested `agent_mode` or `attachments` is blocked pre-socket with `422` (`INCOMPATIBLE_MODEL`), listing compatible configured models and `auto_mode_available`.
- **General Chat Intent Redirection (`< 150ms`):** When `agent_mode == "general"`, deterministic zero-network intent classification detects `image_gen`, `video_gen`, `data_analysis` (including `.csv`/`.xlsx` attachments), `audio_stt`, and `audio_tts` requests, attaching `delegation` metadata in `velqora_meta` (and persisted assistant `metadata_json`) with either `has_compatible_key: true` + `cta_route` or `has_compatible_key: false` + `recommended_providers` + `onboarding_route: "/onboarding"`.

---

## 11. Persistent Chat Folders, Threads, Branching & Search (`/v1/folders`, `/v1/threads`)

- **Strict Two-Layer Tenant Isolation:** Every endpoint enforces MFA-verified session + CSRF (`Origin`/`Referer` + double-submit `X-CSRF-Token`), explicit parameterized `WHERE user_id = :uid` filters, and PostgreSQL `FORCE ROW LEVEL SECURITY` on `app.chat_folders`, `app.chat_threads`, and `app.chat_messages`. Cross-tenant IDs return `404`.
- **Folders:** `GET /v1/folders`, `POST /v1/folders`, `PATCH /v1/folders/{folder_id}`, `DELETE /v1/folders/{folder_id}` (deleting a folder sets `chat_threads.folder_id = NULL`).
- **Threads & Full-Text Search:** `GET /v1/threads` (`folder_id`, `q` full-text search across thread titles and message bodies, `include_archived`, `limit`, `offset`), `POST /v1/threads`, `GET /v1/threads/{thread_id}` (returns `thread`, ordered `messages`, and `branch_groups` keyed by `parent_message_id` or `"root"`), `PATCH /v1/threads/{thread_id}` (rename, move `folder_id`, `pinned`, `archived`), `DELETE /v1/threads/{thread_id}` (cascades messages).
- **Conversation Branching & Interrupted Stream Persistence:** `POST /v1/threads/{thread_id}/messages/{message_id}/branch` creates a sibling branch sharing the target message's `parent_message_id`. Supplying optional `thread_id` (and `parent_message_id` / `continue_message_id`) to `POST /v1/chat/completions` persists user and assistant messages automatically, saving partial assistant tokens with `status = "interrupted"` and `provider_error_code` on mid-stream failure and supporting seamless continuation.

---

## 12. Private R2 Media Quarantine, ClamAV Scanning & Moderation (`/v1/media/*`)

- **Quarantine-First Upload (`POST /v1/media/upload`):** Validates file magic bytes, extension allowlist, and per-category size caps (Images `<= 10 MB`, Audio `<= 25 MB`, Documents/Tabular `<= 20 MB`; blocks executables, HTML/SVG scripts in image slots, and MIME spoofing with `422`/`413`), writes strictly to `quarantine/{user_id}/{asset_id}/...`, inserts `app.media_assets` with `scan_status = "pending_scan"`, enqueues `velqora:queue:clamav_scan`, and returns `202 Accepted`.
- **Status & Short-Lived Signed URL (`GET /v1/media/{asset_id}`, `GET /v1/media/{asset_id}/download-url`):** Enforces explicit `user_id` ownership + PostgreSQL `FORCE ROW LEVEL SECURITY` (`404` on cross-tenant access). Signed download URLs (`expires_in <= 900s`) are issued **only** when `scan_status == "clean"` (`409` while `pending_scan`, `422` when `infected` or `scan_failed`, `410` when `deleted`).
- **Delete & Report/Takedown (`DELETE /v1/media/{asset_id}`, `POST /v1/media/{asset_id}/report`):** Deletes the R2 object and marks `scan_status = "deleted"`; content moderation reports (`unsafe_content | copyright | harmful | other`) record `app.content_reports` and trigger immediate rapid R2 takedown when `takedown_immediately=true`.

---

## 13. Multimodal Studios API (`/v1/studios/image/*`, `/v1/studios/voice/*`, `/v1/studios/video/jobs*`)

- **Shared Security & Routing Guards:** All studio mutations require MFA-verified `__Host-velqora_session`, browser CSRF (`Origin`/`Referer` + double-submit `X-CSRF-Token`), and the 2-of-3 Tier 1 workspace gate (`403 onboarding_incomplete`). Manual `model_id` selections lacking the studio's capability (`image_gen`, `stt`, `tts`, `video_gen`) fail pre-socket with `422` (`INCOMPATIBLE_MODEL`), and requests targeting Alibaba Cloud Model Studio (`alibaba-model-studio-sg` / `wan-2.5-t2v` / `qwen-image-plus`) reject with `403` (`terms_acknowledgment_required`) unless `acknowledge_free_quota_terms=true`.
- **Image Studio:** `POST /v1/studios/image/enhance-prompt` expands prompts safely via a healthy text LLM key; `POST /v1/studios/image/generate` (`aspect_ratio`: `1:1 | 16:9 | 9:16 | 4:3`, `style_preset`, `model_id`) and `POST /v1/studios/image/{asset_id}/variations` run bounded `image_gen` failover, store images in private R2 (`users/{user_id}/{asset_id}/...`, `studio_type="image"`, `scan_status="clean"`), and return short-lived signed URLs (`<= 900s`) + `velqora_meta`; `GET /v1/studios/image/gallery` returns paginated user-isolated images (`WHERE user_id = :uid` + `FORCE RLS`) with fresh `<= 900s` signed URLs.
- **Voice & Audio Studio:** `POST /v1/studios/voice/stt` verifies owned audio `scan_status == "clean"` before reading R2 bytes (`409` while `pending_scan`, `422` when `infected`), runs `stt` failover, optionally generates structured `summary` + `action_items` via text LLM, persists `studio_type="audio_stt"`, and returns `{ transcript, summary, action_items, provider_id, model_id }`; `POST /v1/studios/voice/tts` synthesizes English and Indic/multilingual voices into `mp3` or `wav` in private R2 (`studio_type="audio_tts"`) with `<= 900s` signed URLs.
- **Async Video Studio & 4-Frame Storyboard Fallback:** `POST /v1/studios/video/jobs` requires `Idempotency-Key` (header or body `idempotency_key` scoped to `(user_id, idempotency_key)`), enqueueing async jobs on Redis `velqora:queue:video_jobs` (`202` `{ job_id, status: "queued", mode: "video" }`, `max_retries=2`, `max_duration_seconds` hard timeout) or automatically rendering a 4-frame Image Studio **Storyboard Fallback** (`200` `{ job_id, status: "succeeded", mode: "storyboard", frames: [...] }`, `studio_type="storyboard"`) when no `video_gen` key is configured; `GET /v1/studios/video/jobs/{job_id}` returns tenant-isolated progress (`404` cross-tenant), signed video/frame URLs, and sanitized error details, backed by `sweep_orphaned_video_jobs` (`timed_out`) and `cleanup_expired_media_assets` (R2 TTL purge).

---

## 14. Deep Research & Document (RAG) Agent (`/v1/agents/research/*`)

- **Quarantined Document Ingestion (`POST /v1/agents/research/documents`):** Requires MFA-verified session, browser CSRF, and 2-of-3 Tier 1 workspace gate; verifies `user_id` ownership (`404`) and ClamAV `scan_status == "clean"` (`409` pending, `422` infected) before reading PDF/DOCX/TXT bytes from private R2, parses pages safely (blocking zip-bombs and XML `DOCTYPE`/`ENTITY` payloads), chunks with exact `page_number` & `section_heading` provenance, embeds via `Gemini Embed → Jina v5 → Cohere Embed` normalized to 768 dims, and stores in `app.rag_documents` + `app.rag_chunks` under `web_role` + `FORCE ROW LEVEL SECURITY`.
- **Document Listing & Deletion (`GET /v1/agents/research/documents`, `DELETE /v1/agents/research/documents/{document_id}`):** Strictly tenant-isolated (`WHERE user_id = :uid` + RLS); deleting cascades `app.rag_chunks` and returns `404` for foreign `document_id`.
- **Cited Synthesis & Multi-Document Comparison (`POST /v1/agents/research/query`):** Runs `pgvector` cosine similarity search strictly inside the authenticated tenant (plus optional `Jina Reranker v2 → Cohere Rerank v3.5`), returns `[1]`/`[2]` page-cited synthesis (`mode: "synthesis"`) or structured multi-document `comparison_matrix` (`mode: "compare"` with `>= 2` documents) alongside `routing_meta` (including provider terms badges such as Cohere Trial's `Non-Commercial Only`).

---

## 15. Data & Excel Analyst Sandbox & Council Agent (`/v1/agents/data/analyze`, `/v1/agents/council/query`)

- **Data & Excel Analyst (`POST /v1/agents/data/analyze`):** Requires MFA-verified session, browser CSRF, and 2-of-3 Tier 1 workspace gate; enforces tenant ownership (`404`) and ClamAV `scan_status == "clean"` (`409` pending, `422` infected) before reading `.csv`/`.xlsx` bytes from private R2; extracts schema profile, executes AST-validated Python analysis inside the air-gapped Trust Zone 5 sandbox (with 1 bounded repair retry), persists `cleaned.xlsx` in private R2 (`<= 900s` signed URL), and returns `{ schema_profile, summary, charts, cleaned_asset_id, cleaned_download_url, cleaned_expires_in_seconds, execution_ms, sandbox_backend, routing_meta }`.
- **Council / Consensus Agent (`POST /v1/agents/council/query`):** Requires MFA-verified session, browser CSRF, 2-of-3 Tier 1 gate, and at least 2 distinct eligible healthy providers (`422 insufficient_council_providers` otherwise); fans out concurrently via `asyncio.gather` to up to 3 distinct providers (`[Groq, Gemini, Z.ai]` preferred, respecting `privacy_shield` and `allow_paid_escalation`), tolerates partial panelist failures, and runs a 4th Judge synthesis returning `{ responses, judge: { provider_id, model_id, synthesis, consensus_highlights, disagreements }, routing_meta }`.

---

## 16. Hub Virtual API Keys & Routing Settings (`/v1/virtual-keys*`, `/v1/settings/routing`)

- **Virtual Key Management (`GET /v1/virtual-keys`, `POST /v1/virtual-keys`, `DELETE /v1/virtual-keys/{virtual_key_id}`):** Listing requires an MFA-verified session and returns metadata only (`virtual_key_id`, `name`, `key_prefix`, `scopes`, `allowed_agent_modes`, `rpm_limit`, `expires_at`, `last_used_at`, `revoked_at`, `status`, `created_at` — never raw tokens or SHA-256 hashes). Minting (`201`) and revoking (`200`, `404` cross-tenant) require browser CSRF + 5-minute step-up `X-Reauth-Token`; minting generates a cryptographically random `uah_...` token, stores only `key_prefix` + SHA-256 hash in `app.virtual_api_keys` (`FORCE ROW LEVEL SECURITY`, `broker_role` `REVOKE ALL`), and returns `token` strictly once (`secret_shown_once: true`).
- **Dual Gateway Auth (`POST /v1/chat/completions`, `GET /v1/models`):** External OpenAI-compatible clients authenticate via `Authorization: Bearer uah_...` (CSRF-exempt without browser cookies), enforcing constant-time SHA-256 comparison (`hmac.compare_digest`), revocation/expiry (`401`), required scopes (`chat.completions` / `models.read`, `403`), optional `allowed_agent_modes` (`403`), per-key Redis sliding-window `rpm_limit` (`429` + `Retry-After`), and `last_used_at` updates.
- **Zero-Burn Paid Escalation Settings (`GET /v1/settings/routing`, `PATCH /v1/settings/routing`):** Persists per-user `allow_paid_escalation` (default `false`) and `privacy_shield` (default `false`) in `app.user_preferences` (`FORCE ROW LEVEL SECURITY`). Auto Mode (`model="auto"`) never escalates to Tier 4 paid keys unless `allow_paid_escalation` is `true`, ranks Tier 4 strictly after free Tier 1–3 candidates, and tags escalated responses with `velqora_meta.paid_escalation = true`.

---

## 17. Telemetry, Quota, Ops RBAC & Provider Canary Status (`/v1/status`, `/v1/quota/summary`, `/v1/ops/telemetry`, `/metrics`)

- **Public Hub & Canary Status (`GET /v1/status`):** Read-only public feed returning overall Hub health (`operational | degraded | outage`), `last_canary_at`, and per-provider/model statuses (`operational | degraded | outage | deprecated`), latency buckets, and `canary_latency_ms` from `ProviderCanaryRunner` (Redis snapshot with in-memory/catalog fallback; zero internal hostnames or secrets).
- **Tenant-Isolated User Quota & Key Health (`GET /v1/quota/summary`):** Authenticated session or scoped `uah_...` virtual key; strictly scoped to `user_id`, returning `key_health` (`active_keys`, `cooling_down_keys`, `invalid_keys`, `expiring_soon_keys`), live Redis `cooldown_timers`, `tier_breakdown` across Tiers 1–4, `virtual_key_usage`, and `paid_escalation` state.
- **Internal Ops Telemetry & Prometheus Scrape (`GET /v1/ops/telemetry`, `GET /metrics`):** Requires ops/admin authorization (`is_ops` or `OPS_ADMIN_EMAILS_CSV`, returning `403` for standard users); exposes sanitized `ttft_ms` p50/p95, `tokens_per_sec`, `failover_rate`, `429_rate_by_provider`, `key_broker_decrypt_rate`, `active_sse_streams`, and redacted `active_alerts` in JSON or Prometheus 0.0.4 text format.
- **Sprint 6 Web Views (`web/src/components/settings/`, `web/src/components/status/`, `web/src/components/ops/`):** `/workspace/developer-keys` uses the typed OpenAPI client and existing step-up modal, reveals a newly minted token only in transient component state, and clears it on close. `/workspace/quota` reads quota and routing preferences and patches paid escalation. Public `/status` renders the provider canary feed; workspace pages show a dismissible degraded/outage banner. `/workspace/ops` renders sanitized metrics or a restricted-access state on `403`.

---

## 18. GDPR Data Export, Account Crypto-Shred Deletion & Admin Controls (`/v1/account/*`, `/v1/admin/*`)

- **Self-Service GDPR Data Export (`POST /v1/account/export`):** Requires an MFA-verified session, browser CSRF, and an active 5-minute step-up `X-Reauth-Token` (`403 reauth_required` otherwise). Returns `200 OK` (`application/zip`, `Content-Disposition: attachment; filename="velqora-gdpr-export.zip"`) containing strictly tenant-scoped `profile.json`, `keys_metadata.json`, `conversations.json`, `documents.json`, `media_assets.json`, `virtual_keys.json`, and `audit_log.json` with masked previews/prefixes only (never decrypted API keys, wrapped DEKs, password hashes, or session/virtual tokens).
- **Full Account + True Crypto-Shred Deletion (`POST /v1/account/delete`):** Requires session, browser CSRF, 5-minute step-up `X-Reauth-Token` (`403 reauth_required`), and JSON body `{"confirm_phrase": "DELETE MY ACCOUNT"}` (`400` on mismatch). Destroys the user's DEK and encrypted vault keys in `key-broker/` first (causing subsequent `unwrap_for_call` requests to fail closed with `404`/`410`), purges all user R2 objects (`users/{user_id}/...` & `quarantine/{user_id}/...`), deletes all tenant DB records (chats, RAG, media, virtual keys, user account), revokes all sessions, clears session cookies, logs an immutable zero-PII `crypto_shred_account` audit event, and returns `200 OK` with deletion counts.
- **Admin User Suspension (`POST /v1/admin/users/{user_id}/suspend`, `POST /v1/admin/users/{user_id}/unsuspend`):** Strictly ops/admin-gated (`403` for standard users). Suspending sets `is_active = false` and revokes active sessions; both authenticated sessions and `Authorization: Bearer uah_...` virtual key calls for suspended users immediately fail closed with `403` (`error.code = "account_suspended"`).
- **Emergency Key-Broker Kill Switch (`GET /v1/admin/kill-switch`, `POST /v1/admin/kill-switch`):** Strictly ops/admin-gated (`403` for standard users). Accepts `{ "global_decrypt_disabled": bool, "disabled_providers": list[str], "reason": str }`, updates both Zone 3 (`AutoRouter` skips disabled providers) and Zone 4 (`key-broker/` immediately rejects `unwrap_for_call` with `503 kill_switch_active`), and emits redacted admin/broker audit logs.
- **Sprint 7 Web Legal, Privacy & Admin Views (`web/src/lib/account-privacy.ts`, `web/src/components/settings/AccountPrivacyPanel.tsx`, `web/src/components/ops/AdminControlsPanel.tsx`, `web/src/app/legal/*`):** `/workspace/privacy` wraps `AccountPrivacyClient` with automatic single-retry step-up re-auth on `POST /v1/account/export` (`application/zip` blob download) and `POST /v1/account/delete` (`"DELETE MY ACCOUNT"` confirmation dialog); `/workspace/admin` drives `GET/POST /v1/admin/kill-switch` and `POST /v1/admin/users/{user_id}/suspend|unsuspend` with explicit `403` restricted state; public `/legal/privacy` and `/legal/terms` routes and non-blocking `CookieConsentBanner` operate cleanly without authentication or secret storage.

---

## 19. Responsible Disclosure Metadata (`GET /.well-known/security.txt`)

- **RFC 9116 Dual-Origin Disclosure Endpoint (`GET /.well-known/security.txt`):** Public unauthenticated endpoint served identically from both Core Gateway (`api/`) and Next.js (`web/public/.well-known/security.txt`) with `Content-Type: text/plain; charset=utf-8` and `Cache-Control: public, max-age=3600`, declaring `Contact: mailto:security@velqora.dev`, future ISO-8601 UTC `Expires:`, `Preferred-Languages: en`, `Canonical: https://velqora.dev/.well-known/security.txt`, and `Policy:` pointing to [`docs/SECURITY.md`](SECURITY.md).
