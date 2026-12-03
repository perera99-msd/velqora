# VELQORA — Project Context & Executive Onboarding

**Tagline:** *VELQORA — One Universe. Infinite Intelligence.*
**Category:** Zero-Burn Bring-Your-Own-Key (BYOK) AI Gateway & Multi-Agent Workspace

---

## 1. Product Vision & Phased Rollout

VELQORA provides a unified web AI workspace (ChatGPT/Gemini/DeepSeek-grade UX) powered by a Zero-Trust BYOK Routing Engine. Users connect their own free (and optionally paid) provider API keys via a 2-minute non-technical wizard to unlock **8 specialized AI agents**, per-user chat histories, intelligent **Auto Mode** routing, real-time rate-limit failover, mid-stream failure recovery, and an OpenAI-compatible Virtual Developer Gateway (`/v1`).

- **Phase 1 — Internal Production Dogfooding (Core Team):** Full platform deployed to Staging / Internal Prod using pooled free keys across all 8 agents to harden failover, sandbox stability, and provider registry accuracy.
- **Phase 2 — Public Free BYOK Launch:** Open public registration following third-party penetration testing, legal sign-off, and SSE soak testing. Users supply their own keys, eliminating per-token LLM burn for platform operators.

---

## 2. Core Technology Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend (`web/`)** | Next.js 15 (App Router, TypeScript), Tailwind CSS, shadcn/ui, SSE client, separate-origin `usercontent.<domain>` Artifact Viewer |
| **Core API & Gateway (`api/`)** | Python 3.12, FastAPI, Pydantic v2, async provider adapters, LangGraph orchestration, OpenAI-compatible `/v1` virtual proxy, structured JSON logging, OpenTelemetry |
| **Isolated Key Broker (`key-broker/`)** | Minimal internal-only Python FastAPI service with exclusive Cloud KMS IAM access, AES-256-GCM AAD envelope encryption, and zero access to chat/RAG tables |
| **Database & Vector Store** | Neon PostgreSQL 16 + `pgvector`, mandatory `user_id` filters + PostgreSQL Row-Level Security (RLS), separated DB roles, Alembic migrations |
| **State, Queues & Circuit Breakers** | Redis (RPM/RPD token buckets, cooldown state, per-user/IP rate limits, Video Studio async queue, ClamAV scan queue) |
| **Storage & Malware Scanning** | Cloudflare R2 (private buckets, quarantine prefix, expiring signed URLs, TTL lifecycle cleanup) + isolated ClamAV worker |
| **Code Execution Sandbox** | Ephemeral per-run gVisor (`runsc`) containers (or Firecracker microVMs per ADR-002), `--network=none`, read-only rootfs, bounded `/tmp` |
| **Security & CI/CD** | Cloud KMS + GitHub OIDC, `gitleaks`, `pip-audit`, `npm audit`, Trivy, JSON Schema registry gate |

---

## 3. Five Trust Boundaries

1. **Zone 1 — Public Web & Edge (`web/`):** WAF/CDN, Cloudflare Turnstile, strict CSP, CSRF, `httpOnly`/`Secure`/`SameSite=Lax` cookies.
2. **Zone 2 — Untrusted Artifact Origin (`usercontent.<domain>`):** Isolated origin for AI-generated HTML/React/Mermaid previews in `<iframe sandbox>`.
3. **Zone 3 — Core Application & Gateway (`api/`):** Auth, chat, RAG, Auto Mode routing, failover, outbound provider calls. No KMS IAM access.
4. **Zone 4 — Isolated Key Broker (`key-broker/`):** No public ingress. Unwraps a single key per outbound call; enforces decrypt-rate anomaly alerts.
5. **Zone 5 — Untrusted Execution & Scanning:** Air-gapped gVisor/Firecracker Python sandbox + isolated ClamAV scanner with zero secrets or internal network access.

---

## 4. Team-Scalable Engineering Tracks

| Track | Scope & Owned Directories |
| :--- | :--- |
| **Track 1 — Security, Vault & Infrastructure** | `key-broker/`, `infra/`, `.gitleaks.toml`, `SECURITY.md`, `docs/adr/`, `docs/THREAT_MODEL_STRIDE.md`, `docs/SECURITY_BREACH_RUNBOOK.md` — KMS envelope encryption, Postgres RLS/roles, Alembic, sandbox runtime, ClamAV, CI/CD OIDC |
| **Track 2 — Gateway, Routing & Agents** | `api/`, `registry/`, `mock-server/`, `docs/openapi/` — OpenAPI v1 contract, signed `models.json` registry, provider adapters, Auto Mode 4-stage scorer, Redis circuit breaker, mid-stream recovery, 8 LangGraph agents, Virtual `/v1` API |
| **Track 3 — Web Workspace, Studios & Onboarding** | `web/` — Next.js 15 UI, Auth/MFA/Re-Auth flows, Guided Key Onboarding Wizard, Chat/SSE UX, separate-origin Artifact Viewer, 8 Studio UIs, Quota Dashboard, Status Page, WCAG 2.1 AA, Mobile UX |
| **Track 4 — Quality, Testing & Documentation** | `tests/`, `docs/` — Mock provider failure scenarios, OpenAPI contract tests, cross-tenant RAG & secret-leak tests, Playwright E2E, k6 SSE soak tests, living documentation & Sprint Board |

---

## 5. Sprint Roadmap Overview (Sprints 0–7)

| Sprint | Milestone | Focus |
| :--- | :--- | :--- |
| **Sprint 0** | Foundation, Contracts, Threat Model & Mock Server | Monorepo, `.antigravityrules`, CI/security gates, STRIDE, ADRs 001–004, OpenAPI v1, Mock Server, Registry, Service Skeletons |
| **Sprint 1** | Zero-Trust Auth, Key Broker & Onboarding | Session/MFA/Re-auth, KMS Envelope Encryption, Postgres RLS/roles, Global Redaction + Secret-Leak Sentinel Test, Tier 1–2 Wizard |
| **Sprint 2** | Routing Engine, Adapters & Failover | Tier 1–2 adapters, Key-to-Host binding, SSRF Custom Provider, Auto Mode scorer, Privacy Shield, Redis Circuit Breaker, Mid-Stream Recovery |
| **Sprint 3** | Core Chat Workspace, General & Coding Agents | Responsive Light/Dark WCAG AA UI, Chat History/Folders/Branching, Intent Redirection, Coding Diff & `usercontent.<domain>` Artifact Viewer |
| **Sprint 4** | Multimodal Studios + File Safety | R2 signed URLs + ClamAV pipeline, Image Studio (FLUX + Report/Takedown), Voice Studio (STT/TTS), Async Video Studio + Storyboard Fallback |
| **Sprint 5** | Power Agents (Sandbox, RAG & Council) | Ephemeral gVisor/Firecracker Data/Excel Analyst, Tenant-isolated `pgvector` Deep Research RAG, 3-Model parallel Council + Judge |
| **Sprint 6** | Virtual Gateway, Tier 3/4, Ops & Reliability | Virtual `/v1` (`vq_` keys), Paid Escalation, Quota & Internal Ops Dashboards, Provider Canary + Status Page, k6 SSE soak + DR restore drill |
| **Sprint 7** | Legal, Security Audit & Phase 2 Launch | Privacy/ToS/Cookie banner, GDPR export & crypto-shredding, Abuse tools, `security.txt`, 3rd-Party Pen Test, Phase 1 soak sign-off -> `main` |

---

## 6. Local Development Quickstart

1. Review `.antigravityrules` and `docs/ARCHITECTURE.md`.
2. Start local Postgres (`pgvector`), Redis, Mock Server, API, and isolated Key Broker:
   ```bash
   make up
   ```
3. Validate schemas, linting, and tests:
   ```bash
   make validate-registry
   make lint
   make test
   ```
4. Follow the **Verification Gate**: branch from `develop` -> implement with Antigravity -> run local checks & `gitleaks` -> open PR to `develop` -> peer review -> update `docs/SPRINT_BOARD.md`.
