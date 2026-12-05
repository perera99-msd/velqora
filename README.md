<div align="center">

# 🌌 VELQORA — *One Universe. Infinite Intelligence.*

**Zero-Burn Bring-Your-Own-Key (BYOK) AI Gateway & Multi-Agent Workspace**

[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](api/pyproject.toml)
[![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)](web/package.json)
[![FastAPI](https://img.shields.io/badge/FastAPI-Gateway-009688?logo=fastapi&logoColor=white)](api/app/main.py)
[![PostgreSQL 16](https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-4169E1?logo=postgresql&logoColor=white)](infra/postgres/init-roles.sql)
[![Security: Zero-Trust BYOK](https://img.shields.io/badge/Security-Zero--Trust%20BYOK-10B981)](SECURITY.md)
[![OpenAPI 3.1](https://img.shields.io/badge/OpenAPI-3.1.0-6BA539?logo=openapiinitiative&logoColor=white)](docs/openapi/v1.yaml)

[Architecture](#-architecture--five-trust-zones) •
[Routing & Failover](#-auto-router--real-time-failover-workflow) •
[8 Agents](#-eight-specialized-ai-agents) •
[Provider Tiers](#-verified-provider-strategy-tiers-14) •
[Zero-Trust Security](#-zero-trust-security-matrix) •
[Quick Start](#-quick-start-local-development) •
[Docs](#-documentation--track-ownership)

</div>

---

## ✨ Why VELQORA?

VELQORA unifies **8 specialized AI agents** inside a ChatGPT/Gemini-grade web workspace powered by a **Zero-Trust BYOK Routing Engine**. Users connect their own free-tier (and optional paid) API keys in ~2 minutes—eliminating operator per-token LLM burn while delivering resilient streaming, privacy controls, and an OpenAI-compatible Virtual Developer Gateway (`/v1/chat/completions`).

| Capability | What It Solves | How VELQORA Implements It |
| :--- | :--- | :--- |
| 💸 **Zero-Burn BYOK** | Eliminates platform token spend | Users bring Tier 1–4 keys via a guided 2-of-3 Starter Wizard; `web/` never calls providers directly |
| ⚡ **Auto Mode + Failover** | Free tiers hit `429` RPM/RPD & `5xx` drops | 4-stage `AutoRouter` + Redis circuit breakers + bounded 3-hop failover & mid-stream recovery |
| 🔐 **Write-Only Key Vault** | Plaintext keys must never leak | Isolated Zone 4 `key-broker/` with KMS envelope encryption, `AAD` binding, and zero "Reveal Key" APIs |
| 🛡️ **Privacy Shield** | Free endpoints may train on prompts | One-click toggle strictly filters to `zero_training_eligible` providers (e.g., Groq, Z.ai, Cloudflare) |
| 🧩 **8 Specialized Studios** | One prompt box doesn't fit every task | Capability-aware routing across chat, coding, RAG, data, vision, image, voice, and council consensus |

---

## 🏗️ Architecture & Five Trust Zones

VELQORA isolates every layer across **five strict trust boundaries** so a compromise in any single component cannot expose user API keys or cross-tenant data:

```mermaid
flowchart TB
  User["👤 User Browser / Mobile"] -->|"HTTPS + Turnstile + Origin/CSRF"| Z1

  subgraph Z1["🛡️ Zone 1: Public Web & Edge (web/)"]
    NextJS["Next.js 15 App Router<br/>Per-Request Nonce CSP • httpOnly __Host- Cookies<br/>In-Memory CSRF & Step-Up Re-Auth"]
  end

  subgraph Z2["🧪 Zone 2: Untrusted Artifact Origin"]
    Iframe["usercontent.&lt;domain&gt;<br/>Sandboxed &lt;iframe&gt; • Zero Cookies • Zero Parent DOM"]
  end

  subgraph Z3["⚡ Zone 3: Core Application & Gateway (api/)"]
    Gateway["FastAPI Gateway<br/>AutoRouter • ChatGatewayExecutor • EgressGuard"]
    Redis[("🔴 Redis<br/>Cooldowns • Circuit Breakers • Rate Limits")]
    PGApp[("🐘 PostgreSQL 16 + pgvector<br/>app schema + RLS (web_role)")]
    R2[("☁️ Cloudflare R2<br/>Private Buckets + Quarantine")]
  end

  subgraph Z4["🔐 Zone 4: Isolated Key Broker (key-broker/)"]
    Broker["Internal-Only Key Broker<br/>No Public Ingress • RLIMIT_CORE=0 • Ed25519 Anti-Replay"]
    PGVault[("🗄️ PostgreSQL vault schema<br/>Wrapped DEKs • AAD Ciphertext • Immutable Audit")]
    KMS["☁️ Cloud KMS<br/>Non-Exportable Root Key"]
  end

  subgraph Z5["🧱 Zone 5: Air-Gapped Execution & Scanning"]
    Sandbox["gVisor / Firecracker Sandbox<br/>--network=none • Read-Only FS"]
    ClamAV["🦠 Isolated ClamAV Scanner"]
  end

  User -->|"Isolated Preview"| Iframe
  Z1 -->|"Session Cookie + CSRF + SSE"| Gateway
  Gateway --> Redis
  Gateway --> PGApp
  Gateway --> R2
  Gateway -->|"vault_net: Ed25519 JWT (<=60s, jti)"| Broker
  Broker --> PGVault
  Broker -->|"IAM Wrap / Unwrap"| KMS
  Gateway -->|"Zero-Secret Job Dispatch"| Sandbox
  R2 -->|"Quarantine Scan"| ClamAV
  Gateway -->|"Key-to-Host + DNS SSRF Guard"| Ext["🌐 External AI Providers (Tiers 1–4 & Overflow)"]
```

---

## 🔁 Auto-Router & Real-Time Failover Workflow

Every `POST /v1/chat/completions` call runs through a **4-stage Auto-Router**, **Redis Circuit Breaker**, and **bounded failover executor** (`max_attempts = 3`) with seamless pre-token rerouting and zero-duplication post-token continuation recovery:

```mermaid
sequenceDiagram
  autonumber
  participant U as 👤 Web Workspace (web/)
  participant G as ⚡ Core Gateway (api/)
  participant R as 🔴 Redis Health Tracker
  participant K as 🔐 Key Broker (Zone 4)
  participant P1 as 🌐 Primary Provider
  participant P2 as 🌐 Secondary Provider

  U->>G: POST /v1/chat/completions (Session + CSRF, stream=true)
  G->>G: Verify MFA Session, Rate Limits & 2-of-3 Tier 1 Gate
  G->>R: Check cooldowns & circuit breakers (zero secrets in Redis)
  G->>G: AutoRouter 4-Stage Scoring (Agent Mode + Privacy Shield)
  G->>K: POST /internal/v1/keys/unwrap-for-call (Ed25519 JWT)
  K-->>G: Ephemeral plaintext SecretStr (single outbound call)
  G->>G: EgressGuard (HTTPS + Key-to-Host + Public IP DNS Check)
  G->>P1: Outbound streaming request (no redirects)

  alt Pre-Token 429 / 401 / 5xx / Timeout
    P1-->>G: Error before first token
    G->>R: Record 429 Cooldown / Failure Counter
    G->>K: POST /internal/v1/keys/record-use (mark_invalid if 401/403)
    G->>P2: Promote Candidate #2 (pre-HTTP-200)
    P2-->>G: Healthy SSE stream
    G-->>U: event: velqora.meta (failover pill) + token chunks + [DONE]
  else Mid-Stream Interruption (after N tokens)
    P1--xG: Stream drop / SSE error frame
    G->>P2: Continuation prompt + StreamContinuationDeduplicator
    P2-->>G: Remaining tokens (overlapping prefix stripped)
    G-->>U: event: velqora.meta (recovered_midstream=true) + continuation + [DONE]
  end
```

### Circuit Breaker State Machine

```mermaid
stateDiagram-v2
  [*] --> HEALTHY
  HEALTHY --> COOLING_DOWN: HTTP 429 -> Redis TTL (Retry-After or 60s)
  HEALTHY --> CIRCUIT_OPEN: N consecutive 5xx / Timeouts -> Open TTL (60s)
  HEALTHY --> INVALID: HTTP 401/403 -> Zone 4 metadata status='invalid'
  COOLING_DOWN --> HEALTHY: Cooldown TTL expires
  CIRCUIT_OPEN --> HEALTHY: Open TTL expires / Success resets counter
  INVALID --> HEALTHY: User replaces or re-verifies key in Vault
```

---

## 🤖 Eight Specialized AI Agents

| # | Emoji | Agent Mode (`agent_mode`) | Required / Preferred Capabilities | Min Context | Optimization Focus |
| :-: | :-: | :--- | :--- | ---: | :--- |
| **1** | 💬 | **General Chat & Orchestrator** (`general`) | `text` • `tool_calling` | 32,000 | Balanced responsiveness & automatic failover |
| **2** | 💻 | **Code & Architecture** (`coding`) | `text`, `coding` • `tool_calling`, `long_context` | 128,000 | Code accuracy, diffs, & tool calling |
| **3** | 🔬 | **Deep Research & RAG** (`deep_research`) | `text`, `long_context` • `tool_calling` | 200,000 | Long-context synthesis (`1M` Gemini / `200K` Z.ai) |
| **4** | 📊 | **Data & Excel Analyst** (`data_analyst`) | `text`, `coding` • `tool_calling`, `long_context` | 128,000 | Structured reasoning, SQL, & schema precision |
| **5** | 👁️ | **Vision & Multimodal** (`vision`) | `text`, `vision_in` • `long_context`, `tool_calling` | 128,000 | Image, diagram, & document understanding |
| **6** | 🎨 | **Image Studio** (`image_studio`) | `text` • `tool_calling` | 32,000 | Prompt enhancement & visual composition |
| **7** | 🎙️ | **Voice & Audio Studio** (`voice_studio`) | `text` • `tool_calling` | 32,000 | Ultra-low TTFT (`speed_weight = 0.35`) |
| **8** | ⚖️ | **Council / Consensus** (`council`) | `text` • `coding`, `long_context`, `tool_calling` | 128,000 | High-capability multi-perspective reasoning |

---

## 🌐 Verified Provider Strategy (Tiers 1–4)

All provider endpoints, adapters, rate limits, and privacy flags are governed by the schema-validated catalog in [`registry/models.json`](registry/models.json) and [`registry/egress-allowlist.json`](registry/egress-allowlist.json).

| Tier | Onboarding Rule | Providers | Privacy & Quota Highlights |
| :---: | :--- | :--- | :--- |
| **🥇 Tier 1** | **Mandatory Starter Pack** (Pick **2 of 3**, ~2 min, no card) | **Google AI Studio (Gemini)**, **Groq**, **OpenRouter (`:free`)** | Unlocks `/workspace`; Groq is Zero-Training; Google/OpenRouter carry clear UI term badges |
| **🥈 Tier 2** | **Power Pack + Overflow** (Optional free accelerators) | **Cloudflare Workers AI**, **Z.ai**, **NVIDIA NIM**, + Zero-Key Overflow (**Kilo Code**, **OVHcloud**) | Zero-Training options (`Z.ai`, `Cloudflare`, `OVHcloud`); `10K Neurons/day` edge FLUX & 200K context |
| **🥉 Tier 3** | **Modality & Regional Specialists** | **Deepgram**, **AssemblyAI**, **Gradium**, **Sarvam AI**, **Cohere Trial**, **Jina AI**, **Pollinations**, **Runware**, **Agnes AI**, **BigModel CN**, **Alibaba SG** | Dedicated STT/TTS, Indic LLMs, Embeddings/Rerank, Image & Video (`Free Quota Only` guardrails) |
| **💎 Tier 4** | **Opt-In Paid Escalation** | **Anthropic**, **OpenAI**, **DeepSeek Official**, **Google Gemini Paid**, **OpenRouter Paid** | **Never invoked** unless `allow_paid_escalation = true` is explicitly enabled |

---

## 🛡️ Zero-Trust Security Matrix

| Security Layer | Implementation | Verification |
| :--- | :--- | :--- |
| **🔑 Envelope Encryption** | Cloud KMS (or `local-kms` in dev) wraps per-user 256-bit DEKs; API keys encrypted with AES-256-GCM + length-prefixed `AAD = user_id \|\| provider_id \|\| key_id` + `key_version` + one-click crypto-shredding | [`tests/unit/test_key_broker_crypto.py`](tests/unit/test_key_broker_crypto.py), [`tests/security/test_key_broker_tokens_and_api.py`](tests/security/test_key_broker_tokens_and_api.py) |
| **🙈 Write-Only Key API** | Plaintext exists in RAM strictly for one outbound call (`SecretStr` cleared in `finally:`); zero "Reveal Key" paths; `POST /v1/keys/{id}/test` & `use` audited in `vault.key_audit_log` | [`tests/security/test_keys_reauth_broker_sentinel.py`](tests/security/test_keys_reauth_broker_sentinel.py), [`tests/security/test_key_test_endpoint.py`](tests/security/test_key_test_endpoint.py) |
| **🧹 Independent Side-Channel Redaction** | Zero shared imports between `api/` and `key-broker/`; independent redactors scrub `gsk_`, `sk-`, `AIza`, `nvapi-`, `thsk-`, `vq_`, `Bearer` across logs, Uvicorn, and Sentry `before_send` | [`tests/security/test_redaction_modules.py`](tests/security/test_redaction_modules.py), [`tests/security/test_secret_leak.py`](tests/security/test_secret_leak.py) |
| **🧱 Postgres RLS & Role Separation** | `web_role` (`api/`) has `SELECT`-only on `vault.key_metadata` and zero access to `vault_keys` / `user_deks` / `key_audit_log`; `velqora_broker` enforces `FORCE ROW LEVEL SECURITY` | [`tests/security/test_key_broker_postgres_rls.py`](tests/security/test_key_broker_postgres_rls.py) |
| **🌍 Outbound Egress & SSRF Guard** | `EgressGuard` enforces HTTPS-only, `provider_id -> host` allowlist, pre-connect DNS checks blocking loopback/private/link-local (`169.254.169.254`)/CGNAT IPs, and `follow_redirects=False` | [`tests/security/test_egress_guard.py`](tests/security/test_egress_guard.py) |
| **🕸️ Web & Session Hardening** | `__Host-` `httpOnly`/`Secure`/`SameSite=Lax` cookies, Argon2id, encrypted TOTP MFA, WebAuthn passkeys, fail-closed Turnstile, Origin + double-submit CSRF, step-up re-auth, nonce-based CSP | [`tests/security/test_auth_flows_and_cookies.py`](tests/security/test_auth_flows_and_cookies.py), [`tests/security/test_auth_csrf_turnstile_ratelimit.py`](tests/security/test_auth_csrf_turnstile_ratelimit.py), [`web/tests/unit/accessibility-axe.test.tsx`](web/tests/unit/accessibility-axe.test.tsx) |

---

## 📁 Monorepo Layout

```text
velqora/
├── .antigravityrules        # Mandatory engineering, security & CI constitution
├── PROJECT_CONTEXT.md       # Executive onboarding brief & sprint roadmap
├── Makefile                 # Local stack, lint, test, ci-local & secret-scan targets
├── registry/                # Signed late-2026 provider catalog, Draft 2020-12 schemas & egress allowlist
├── docs/                    # Architecture, STRIDE threat model, OpenAPI 3.1 (v1.yaml), ADRs 001–004, Sprint Board
├── web/                     # Next.js 15 (App Router, TypeScript, Tailwind) Onboarding & Chat Workspace
├── api/                     # FastAPI Core Gateway (Auth, Vault Gateway, AutoRouter, EgressGuard, Alembic)
├── key-broker/              # Isolated Zone 4 KMS envelope encryption service (RLIMIT_CORE=0)
├── mock-server/             # Deterministic provider simulator (429, 401, 503, slow TTFT, mid-stream drop)
├── infra/                   # Docker Compose stack, local-kms, PostgreSQL RLS/role init
└── tests/                   # Unit, contract, security sentinel, and Playwright E2E suites
```

---

## 🚀 Quick Start (Local Development)

### 1. Start the Local Stack
```bash
# Starts PostgreSQL (pgvector + RLS roles), Redis, local-kms, Mock Server, API, and Key Broker
make up
```

### 2. Run the Full Verification Gate
```bash
# Validates registry schemas, OpenAPI 3.1, Ruff lint/format, Pytest (incl. secret-leak sentinel), and Web build/tests
make ci-local
```

### 3. Run Individual Checks
| Target / Command | Purpose |
| :--- | :--- |
| `make validate-registry` | Validate `registry/models.json`, `egress-allowlist.json`, and `feature-flags.json` against Draft 2020-12 schemas |
| `make lint` | Run `ruff check` and `ruff format --check` across `api/`, `key-broker/`, `mock-server/`, `scripts/`, and `tests/` |
| `make test` | Run backend unit, contract, and security `pytest` suites |
| `cd web && npm test` | Run Vitest component/SSE tests + light & dark WCAG 2.1 AA `axe-core` checks |
| `cd web && npm run test:e2e` | Run Playwright Chromium end-to-end onboarding & streaming chat failover suites |
| `make secret-scan` | Run `gitleaks` across repository commits with [`.gitleaks.toml`](.gitleaks.toml) |

---

## 📚 Documentation & Track Ownership

VELQORA is organized into four team-scalable engineering tracks (**Track 1**: Security, Vault & Infra • **Track 2**: Gateway, Routing & Agents • **Track 3**: Web Workspace & Onboarding • **Track 4**: Quality, Testing & Docs):

- [`PROJECT_CONTEXT.md`](PROJECT_CONTEXT.md) — Product vision, 5 trust zones, and Sprint 0–7 roadmap
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — End-to-end request lifecycle, Auto Mode scoring, and circuit breakers
- [`docs/API_CONTRACTS.md`](docs/API_CONTRACTS.md) & [`docs/openapi/v1.yaml`](docs/openapi/v1.yaml) — Authoritative OpenAPI 3.1.0 & SSE protocol spec
- [`docs/adr/README.md`](docs/adr/README.md) — Architecture Decision Records (`ADR-001` through `ADR-004`)
- [`docs/THREAT_MODEL_STRIDE.md`](docs/THREAT_MODEL_STRIDE.md) & [`docs/SECURITY_BREACH_RUNBOOK.md`](docs/SECURITY_BREACH_RUNBOOK.md) — Threat model & incident response
- [`docs/SPRINT_BOARD.md`](docs/SPRINT_BOARD.md) & [`CHANGELOG.md`](CHANGELOG.md) — Live sprint progress & release history
- [`CONTRIBUTING.md`](CONTRIBUTING.md) & [`SECURITY.md`](SECURITY.md) — Contribution rules, commit signing, and disclosure policy
