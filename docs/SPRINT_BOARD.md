# VELQORA — Agile Sprint Board (Sprints 0–7)

> **Document Owner:** Track 4 (QA & Docs) with Track 1–3 Leads
> **Operating Loop:** Execute ticket -> run local tests & `gitleaks` -> PR to `develop` -> peer review -> update this board.

---

## Sprint 0 — Foundation, Contracts, Threat Model & Mock Server (Current)

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S0-01` | Track 1 | Monorepo scaffold, `.antigravityrules`, `PROJECT_CONTEXT.md`, hygiene configs, `CODEOWNERS` | None | `Done` |
| `S0-02` | Track 1 | Archive reference PDF to `docs/reference/` & local Git `main`/`develop` Flow | `S0-01` | `Done` |
| `S0-03` | Track 1 | Written `THREAT_MODEL_STRIDE.md` & `SECURITY_BREACH_RUNBOOK.md` | `S0-01` | `Done` |
| `S0-04` | Track 1 | ADRs `001`–`004` (Auth, Sandbox, KMS Envelope, `pgvector` RLS) | `S0-01` | `Done` |
| `S0-05` | Track 1 | `key-broker/` skeleton (`RLIMIT_CORE=0`, `hmac.compare_digest`) + `infra/` Compose & Postgres roles | `S0-04` | `Done` |
| `S0-06` | Track 2 | Signed `registry/models.json`, Draft 2020-12 schemas, `egress-allowlist.json`, `feature-flags.json` | `S0-01` | `Done` |
| `S0-07` | Track 2 | `docs/openapi/v1.yaml` (OpenAPI 3.1) + `docs/API_CONTRACTS.md` | `S0-06` | `Done` |
| `S0-08` | Track 2 | `api/` FastAPI + Alembic skeleton + global secret-redacting logger + `mock-server/` simulator | `S0-07` | `Done` |
| `S0-09` | Track 3 | `web/` Next.js 15 TypeScript + Tailwind skeleton + `security.txt` + CSP headers | `S0-01` | `Done` |
| `S0-10` | Track 1/4 | CI/CD & Security pipelines (`ci.yml`, `security-scan.yml`, `registry-validate.yml`) + living docs | `S0-06`–`S0-09` | `Done` |

---

## Sprint 1 — Zero-Trust Auth, Key Broker & Non-Tech Onboarding

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S1-01` | Track 1 | Auth (`httpOnly`/`Secure`/`SameSite` cookies, CSRF, Turnstile, MFA/passkeys, step-up re-auth) | `S0-04` (`ADR-001`) | `Done` |
| `S1-02` | Track 1 | KMS envelope encryption in `key-broker/` (per-user DEK, AAD binding, `key_version`, crypto-shred) | `S0-04` (`ADR-003`) | `Done` |
| `S1-03` | Track 1 | Alembic baseline schema + PostgreSQL RLS + `velqora_app`/`velqora_broker` enforcement + immutable audit log | `S0-04` (`ADR-004`) | `Done` |
| `S1-04` | Track 1 | Key Broker decrypt-rate anomaly alerts + email alerts on key mutations | `S1-02` | `Done` |
| `S1-05` | Track 2 | Write-only Vault API (`/v1/keys`), rate-limited `Test Key` endpoint, global log redaction middleware | `S1-02`, `S1-03` | `Done` |
| `S1-06` | Track 3 | Visual Tier 1–2 Non-Tech Key Onboarding Wizard + Hub Power Meter + Re-auth modal | `S1-01`, `S1-05` | `Done` |
| `S1-07` | Track 3 | Cookieless/IP-anonymized onboarding funnel analytics + provider term badges | `S1-06` | `Done` |
| `S1-08` | Track 4 | Automated Sentinel Secret-Leak test across error paths + Key Broker AAD tamper tests | `S1-05` | `Done` |

---

## Sprint 2 — Routing Engine, Adapters, Failover & Compatibility Guard

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S2-01` | Track 2 | Tier 1 adapters (Google AI Studio, Groq, OpenRouter `:free` + SSE error parser) | `S1-05` | `Done` |
| `S2-02` | Track 2 | Tier 2 & Overflow adapters (Cloudflare, Z.ai, NVIDIA NIM, Kilo Code, OVHcloud) | `S2-01` | `In Progress` |
| `S2-03` | Track 2 | Strict Key-to-Host runtime assertion + `egress-allowlist.json` enforcement | `S2-01` | `Done` |
| `S2-04` | Track 2 | SSRF-hardened Custom OpenAI-compatible provider (HTTPS, IP blocklist, connect-time DNS pin, no redirects) | `S2-03` | `Planned` |
| `S2-05` | Track 2 | Auto Mode 4-stage scorer + Privacy Shield filter (`ADR-004`) | `S2-02` | `Done` |
| `S2-06` | Track 2 | Redis Circuit Breaker (`COOLING_DOWN`/`CIRCUIT_OPEN`/`INVALID`) + Pre-stream failover | `S2-05` | `Done` |
| `S2-07` | Track 2 | Mid-stream continuation recovery (zero token duplication) + `POST /v1/chat/completions` + 2-of-3 Tier 1 gate | `S2-06` | `Done` |
| `S2-08` | Track 4 | Full unit, security & contract tests against `mock-server/` (`429`, `401`, `503`, slow TTFT, mid-stream, sentinel leak) | `S2-07` | `Done` |
| `S2-09` | Track 3 | Unlocked Next.js 15 Streaming Chat Workspace (`/workspace`), 8-agent selector, Auto/manual model picker, `velqora.meta` failover pills + WCAG 2.1 AA / Playwright E2E | `S2-07`, `S1-06` | `Done` |

---

## Sprint 3 — Core Chat Workspace, General Chat & Coding Agent

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S3-01` | Track 2 | Persistent threads/messages/folders/branching APIs + General Chat sub-150ms Intent Classifier | `S2-07` | `Done` |
| `S3-02` | Track 2 | Code & Architecture Agent routing, structured diff viewer & artifact preview integration | `S3-01` | `Done` |
| `S3-03` | Track 3 | ChatGPT/Gemini-style responsive UI (Light/Dark modes, WCAG 2.1 AA keyboard/ARIA live regions, `ThreadSidebar` folders/search/branching) | `S1-06`, `S3-01` | `Done` |
| `S3-04` | Track 3 | Auto vs. Manual model picker (disabled incompatible tooltips, provider term badges) + `route_meta` pills | `S3-03` | `Done` |
| `S3-05` | Track 3 | Inline Intent Redirection cards + Missing-Key upsell card + Mid-stream recovery banner | `S3-03` | `Done` |
| `S3-06` | Track 3 | Separate-origin Artifact Viewer (`usercontent.<domain>`) `<iframe sandbox="allow-scripts">` + Coding diff viewer | `S3-02`, `S3-03` | `Done` |
| `S3-07` | Track 4 | E2E chat, redirection, artifact XSS isolation & WCAG accessibility checks | `S3-06` | `Done` |

---

## Sprint 4 — Multimodal Studios (Image, Voice & Video) + File Safety

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S4-01` | Track 1 | Private Cloudflare R2 storage (quarantine + expiring signed URLs + TTL cleanup) + ClamAV worker | `S1-03` | `Done` |
| `S4-02` | Track 2 | Image Studio backend (Cloudflare FLUX, Runware, Pollinations, BigModel, Agnes + Prompt Enhancer) | `S4-01`, `S2-05` | `Done` |
| `S4-03` | Track 2 | Voice Studio backend (Groq Whisper/Orpheus, Deepgram, AssemblyAI, Gradium, Sarvam STT/TTS) | `S4-01`, `S2-05` | `Done` |
| `S4-04` | Track 2 | Async Video Studio queue (idempotency keys, retries, timeouts, orphan sweeper, 4-frame Storyboard Fallback) | `S4-02` | `Done` |
| `S4-05` | Track 3 | Image Studio UI (aspect/style controls, gallery, Report/Takedown) & Voice Studio UI (waveform/MP3/WAV) | `S4-02`, `S4-03` | `Done` |
| `S4-06` | Track 3 | Video Studio UI (progress polling, player, Alibaba Free-Quota-Only modal, Storyboard Fallback view) | `S4-04` | `Done` |
| `S4-07` | Track 4 | Malware upload quarantine tests + video idempotency/orphan-sweeper contract tests | `S4-01`, `S4-04` | `Done` |

---

## Sprint 5 — Power Agents (Data/Excel Sandbox, RAG & Council)

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S5-01` | Track 1 | Ephemeral gVisor/Firecracker Python/Pandas sandbox (`--network=none`, read-only FS, CPU/RAM/PID caps) | `S0-04` (`ADR-002`) | `Done` |
| `S5-02` | Track 2 | Data & Excel Analyst Agent (ClamAV `.csv`/`.xlsx` -> schema profile -> sandbox charts & cleaned `.xlsx`) | `S5-01`, `S4-01` | `Done` |
| `S5-03` | Track 2 | Deep Research RAG Agent (PDF/DOCX/TXT chunking, Gemini/Jina/Cohere embeddings, `pgvector` + RLS) | `S4-01`, `S1-03` | `Done` |
| `S5-04` | Track 2 | Council / Consensus Agent (3-model parallel fan-out + 4th Judge synthesis) | `S2-05` | `Done` |
| `S5-05` | Track 3 | Data Analyst table/chart UI, RAG citation drawer, Council side-by-side + mobile vertical cards | `S5-02`–`S5-04` | `Done` |
| `S5-06` | Track 4 | Automated Cross-Tenant RAG RLS isolation tests & sandbox escape/network-isolation tests | `S5-01`, `S5-03` | `Done` |

---

## Sprint 6 — Virtual Gateway, Tier 3/4 Keys, Ops & Reliability — Complete

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S6-01` | Track 2 | OpenAI-compatible Virtual Developer Gateway (`/v1/chat/completions` & `/v1/models` with scoped `uah_...` keys) | `S2-07` | `Done` |
| `S6-02` | Track 2 | Tier 3 & Tier 4 Zero-Burn Paid Escalation routing & `/v1/settings/routing` (Anthropic, OpenAI, DeepSeek Official, Paid Gemini/OpenRouter) | `S2-05` | `Done` |
| `S6-03` | Track 1 | Scheduled Provider Canary (6–12h cron) + OpenTelemetry/Prometheus Internal Ops Dashboard & alerts | `S2-06` | `Done` |
| `S6-04` | Track 3 | User Quota & Health Dashboard + Public Provider Outage Status Page (`/v1/quota/summary`, `/v1/status`) | `S6-03` | `Done` |
| `S6-05` | Track 4 | Async pytest + k6 SSE concurrent stream load/soak tests (`tests/load/`) | `S3-01`, `S6-01` | `Done` |
| `S6-06` | Track 1 | Neon PostgreSQL PITR + R2 backup restore drill (verifying `RPO <= 15m`, `RTO <= 2h`) | `S1-03`, `S4-01` | `Done` |
| `S6-07` | Track 4 | Full Playwright E2E + WCAG 2.1 AA suite across all 8 agents | `S5-05`, `S6-04` | `Done` |

---

## Sprint 7 — Legal, Security Audit & Phase 2 Public Launch — Complete

| Ticket | Track | Deliverable | Dependencies | Status |
| :--- | :---: | :--- | :--- | :---: |
| `S7-01` | Track 3 | Privacy Policy (`/legal/privacy`), Terms of Service (`/legal/terms`), and Cookie Consent Banner | `S6-07` | `Done` |
| `S7-02` | Track 1/2 | Self-service GDPR Data Export (`JSON`/`ZIP`), Account Privacy UI & Full Account + Crypto-Shred Deletion | `S1-02`, `S1-03` | `Done` |
| `S7-03` | Track 1/3 | Image/Video rapid R2 takedown tooling, Admin suspension & Key-Broker kill switch API + Console UI | `S4-05` | `Done` |
| `S7-04` | Track 1 | Finalize `security.txt`, Breach Runbook drill, Restore Drill verification, and Phase 1 Internal Dogfooding soak sign-off | `S6-05`, `S6-06` | `Done` |
| `S7-05` | Track 1 | Security verification & remediation regression suites (`tests/security/`, Vitest, `axe-core`, Playwright E2E) | `S7-01`–`S7-04` | `Done` |
| `S7-06` | Track 4 | Final Release Audit (`CHANGELOG.md`, docs sync, launch readiness checklist) | `S7-05` | `Done` |
| `S7-07` | All | Merge `develop -> main` and execute Phase 2 Public Free BYOK Launch | `S7-06` | `Ready for Main Merge` |
