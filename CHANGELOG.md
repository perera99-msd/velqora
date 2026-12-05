# Changelog

All notable changes to **VELQORA** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased] - Sprint 2 (Part C)

### Added
- **Streaming Chat Workspace & 8-Agent Selector (`web/src/features/chat/` & `/workspace`):** Replaced the Sprint 1 unlocked workspace placeholder in `web/src/features/onboarding/workspace-gate.tsx` with the responsive `ChatWorkspace` (`chat-workspace.tsx`, `agent-modes.ts`, `markdown-renderer.tsx`), adding mobile drawer + desktop sidebar navigation across VELQORA's 8 specialized agent modes, Auto Mode vs explicit `GET /v1/models` manual model selector (indicating configured key readiness with `/onboarding` shortcuts), Privacy Shield toggle, and markdown code block rendering with Copy buttons.
- **SSE Stream Parser & Failover Telemetry UI (`web/src/lib/api/sse-stream.ts` & `client.ts`):** Implemented chunked `ReadableStream` SSE parsing (`parseSseStream`) with `AbortController` stop/retry controls, smooth manual-scroll-respecting auto-scroll, non-sensitive `velqora.meta` routing/failover pills (e.g., *"Switched to Groq after Google AI Studio rate limit"*), structured `429` countdown/retry and `401`/`403` recovery banners, and hyphenated/underscored provider ID normalization in `web/src/lib/providers/config.ts`.
- **Workspace Vitest, `axe` & Playwright E2E Tests (`web/tests/`):** Added unit/component/SSE parser tests (`chat-workspace.test.tsx`), light/dark WCAG 2.1 AA `axe-core` checks (`accessibility-axe.test.tsx`), and Playwright E2E verification (`chat-workspace.spec.ts`) covering Auto Mode streaming, simulated `429` failover pills, zero external provider network calls, and zero secret leaks in DOM/storage.

## [Unreleased] - Sprint 2 (Part B)

### Added
- **Architecture Decision Record (`docs/adr/ADR-004-auto-routing-and-failover.md`):** Specified 8 specialized agent modes, 4-stage Auto-Router scoring/eligibility rules, Redis cooldown and circuit-breaker state machine, bounded failover budget, mid-stream continuation deduplication, 2-of-3 Tier 1 workspace gate, and Zone 4 `use` audit boundaries.
- **Zone 4 Key Broker `record-use` Audit Endpoint (`key-broker/` & `BrokerClient`):** Added `use` service-token scope and `POST /internal/v1/keys/record-use` writing immutable `event='use'` audit rows and marking `vault.key_metadata.status = 'invalid'` on upstream `401`/`403` authentication rejections.
- **Auto-Router & Redis Circuit Breakers (`api/app/gateway/router.py`):** Implemented `AutoRouter` across 8 agent modes and Tiers 1–4 with `privacy_shield`, `allow_paid_escalation`, and `ProviderHealthTracker` (`RedisProviderHealthTracker` + `InMemoryProviderHealthTracker`), plus `evaluate_tier1_workspace_gate`.
- **Bounded Failover Executor & Mid-Stream Recovery (`api/app/gateway/executor.py`):** Implemented `ChatGatewayExecutor` (max 3 distinct provider/key attempts), pre-token failover on `429`/`401`/`5xx`/timeout with `velqora.meta` telemetry, and post-token continuation recovery with `StreamContinuationDeduplicator`.
- **Streaming & Non-Streaming Chat Gateway (`POST /v1/chat/completions`):** Added OpenAPI-synced `api/app/routes/chat.py` enforcing MFA-verified session + browser CSRF/Origin (while keeping cookie-less `Bearer vq_` Virtual Gateway calls exempt), per-user/IP chat rate limits (`429` + `Retry-After`), 2-of-3 Tier 1 workspace gate (`403 onboarding_incomplete`), `mock-continuation-overlap` scenario, and comprehensive unit/failover/sentinel-leak test suites.

## [Unreleased] - Sprint 2 (Part A)

### Added
- **Outbound Egress Guard & Key-to-Host Binding (`api/app/gateway/`):** Implemented `EgressGuard` enforcing HTTPS-only outbound calls, strict `provider_id -> hostname` allowlist binding from `registry/models.json` & `registry/egress-allowlist.json` (plus retired host blocking), DNS resolution checks blocking loopback/private/link-local (`169.254.169.254`)/CGNAT/IPv4-mapped non-public IPs before socket connect, `follow_redirects=False` (`3xx` rejection), strict timeouts, and Zone 3 `SecretStr` ephemeral plaintext wrappers.
- **Unified Provider Adapters & Mock Simulator (`api/app/gateway/adapters/`):** Implemented OpenAI-compatible (with SSE error-frame detection), Google Gemini (`generateContent`/`streamGenerateContent`), and Anthropic (`/v1/messages`) non-streaming and SSE streaming adapters with normalized exception taxonomy (`ProviderRateLimitError` with `retry_after`, `ProviderAuthError`, `ProviderTimeoutError`, `ProviderUpstreamError`); expanded `mock-server/` with simulated Gemini/Anthropic completions, SSE streams, `403`/`302`/`429`/`503`, and mid-stream drops.
- **Model & Provider Catalog Endpoint (`GET /v1/models`):** Defined OpenAPI 3.1 `ModelCatalogResponse` schema and implemented `GET /v1/models` returning validated registry models/providers enriched with optional non-secret `user_has_key` / `user_key_status` flags.

## [Unreleased] - Sprint 1 (Parts A, B, C & D)

### Added
- **Web Auth, Onboarding Wizard & Hub Power Meter (Part D):** Implemented Next.js 15 App Router auth screens (sign up, sign in, email verification, password reset, TOTP MFA, passkeys, active sessions), global Step-Up Re-Auth Modal with automatic single retry, non-technical 2-of-3 Tier 1 Key Onboarding Wizard with inline `POST /v1/keys/{key_id}/test`, write-only key cards (masked last-4 + fingerprint, zero reveal button), typed-confirmation crypto-shred, data-driven Hub Power Meter, cookieless/no-op-default funnel analytics (`docs/ONBOARDING_ANALYTICS.md`), nonce-based CSP middleware, and Vitest + `axe-core` (light/dark) + Playwright E2E test suites.
- **Side-Channel Protection & Independent Redaction (Part C):** Added independent secret-redaction modules in `api/app/core/redaction.py` and `key-broker/app/core/redaction.py` verified against shared vectors (`tests/security/redaction_vectors.json`), wired into `RequestLoggingMiddleware`, `RedactingJsonFormatter` (`show_locals=False`), Uvicorn access/error log configs, and Sentry `before_send` hooks (stripping frame locals).
- **Rate-Limited Key Verification (Part C):** Implemented `POST /v1/keys/{key_id}/test` with `ProviderTester` (`HttpProviderTester` routing to `mock-server` in `local`/`test`), per-user and per-IP Redis rate limits (`429` + `Retry-After`), ownership checks (`404`), normalized outcomes (`ok`, `invalid`, `rate_limited`, `provider_error`, `timeout`), and Zone 4 `POST /internal/v1/keys/record-test` audit logging (`event='test'`, marking metadata `status='invalid'` on `401`/`403`).
- **Automated Sentinel Secret-Leak Suite (Part C):** Added `tests/security/test_secret_leak.py` verifying zero occurrences of `gsk_SENTINEL_0123456789abcdef` (raw, Base64, URL-encoded, and hex) across stdout/file logs, stub Sentry events, HTTP responses/headers, and formatted tracebacks across all failure modes; enforced as a required step in `.github/workflows/ci.yml` and `Makefile` (`ci-local`).
- **Zero-Trust Auth & Key Vault Gateway (Parts A & B):** Implemented isolated Zone 4 KMS Key Broker (`key-broker/`, AES-256-GCM + length-prefixed AAD, per-user DEKs, lazy/batch re-wrap, crypto-shred, immutable `key_audit_log`, Ed25519 anti-replay tokens) and Zone 3 FastAPI auth (`__Host-` opaque sessions, Argon2id, TOTP encrypted at rest, WebAuthn passkeys, fail-closed Turnstile, CSRF/Origin middleware, step-up re-auth, `BrokerClient`, and Alembic migrations `20261204_0001`–`0002` with PostgreSQL RLS).

## [Unreleased] - Sprint 0

### Added
- **Engineering Constitution & Context:** Added `.antigravityrules` enforcing the 5 trust zones, Zero-Trust Key Vault invariants, SSRF guardrails, `pgvector` + RLS tenant isolation, separate-origin artifact sandboxing, WCAG 2.1 AA standards, and Git/OpenAPI hygiene; added `PROJECT_CONTEXT.md`.
- **Repository Governance & CI/Security:** Added `README.md`, `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md`, `Makefile`, `.gitignore`, `.editorconfig`, `.pre-commit-config.yaml`, `.gitleaks.toml`, `.github/CODEOWNERS`, `.github/dependabot.yml`, PR/Issue templates, and GitHub Actions workflows (`ci.yml`, `security-scan.yml`, `registry-validate.yml`).
- **Living Documentation & ADRs:** Archived authoritative reference PDF to `docs/reference/VELQORA-Master-Architecture-and-Sprint-Roadmap.pdf`; created `ARCHITECTURE.md`, `THREAT_MODEL_STRIDE.md`, `API_CONTRACTS.md`, `AGENTS_SPEC.md`, `MODEL_REGISTRY.md`, `PROVIDER_GUIDES.md`, `SECURITY_BREACH_RUNBOOK.md`, `LEGAL_AND_COMPLIANCE_SPEC.md`, `TESTING_STRATEGY.md`, `SPRINT_BOARD.md`, and ADRs 001–004.
- **Signed Model Registry & Feature Flags:** Added Draft 2020-12 JSON Schemas (`registry/schema/`), verified late-2026 provider catalog (`registry/models.json`), explicit HTTPS egress allowlist (`registry/egress-allowlist.json`), and per-agent/provider flags (`registry/feature-flags.json`).
- **OpenAPI v1 & Service Skeletons:** Added `docs/openapi/v1.yaml` (OpenAPI 3.1.0), runnable FastAPI skeletons for `api/` and isolated `key-broker/`, deterministic `mock-server/` simulating provider failures (`429`, `401`, `503`, slow TTFT, mid-stream error, malformed JSON), Next.js 15 `web/` skeleton with `security.txt`, and `infra/docker-compose.local.yml` with PostgreSQL `pgvector` least-privilege roles.
