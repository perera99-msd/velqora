# VELQORA — One Universe. Infinite Intelligence.

**Zero-Burn Bring-Your-Own-Key (BYOK) AI Gateway & Multi-Agent Workspace**

VELQORA is a web-based multi-agent AI workspace delivering a unified experience across text, code, image, video, data analysis, RAG research, voice, and multi-model consensus—powered by a **Zero-Trust BYOK Routing Engine** with intelligent **Auto Mode**, real-time rate-limit failover, mid-stream failure recovery, and an OpenAI-compatible Virtual Developer Gateway (`/v1`).

---

## Architecture & Five Trust Zones

```mermaid
flowchart LR
  User["Browser / Client"] -->|"HTTPS + Turnstile + CSRF"| Z1["Zone 1: Web & Edge (web/)"]
  User -->|"Sandboxed iframe (No Cookies)"| Z2["Zone 2: Artifact Origin (usercontent.<domain>)"]
  Z1 -->|"Session Cookie / SSE"| Z3["Zone 3: Core Gateway (api/)"]
  Z3 -->|"Internal vault_net (Scoped Unwrap)"| Z4["Zone 4: Isolated Key Broker (key-broker/)"]
  Z4 -->|"IAM Wrap/Unwrap"| KMS["Cloud KMS (Non-Exportable Root Key)"]
  Z3 -->|"Strict Key-to-Host + Egress Allowlist"| Ext["External AI Providers (Tiers 1-4)"]
  Z3 -->|"No Network / No Secrets"| Z5["Zone 5: gVisor/Firecracker Sandbox & ClamAV"]
```

---

## Eight Specialized Agents

| # | Agent | Key Capabilities | Auto Mode Role |
| :---: | :--- | :--- | :--- |
| **1** | **General Chat & Smart Orchestrator** | Multi-turn Q&A, file/image chat, sub-150ms intent redirection | Groq / Gemini 3.8 Flash / OpenRouter / Cloudflare / Z.ai |
| **2** | **Code & Architecture Agent** | Codegen, refactoring, PR/security review, diff viewer, sandboxed Artifact Preview | Gemini 3.8 Flash / OpenRouter / Groq / NVIDIA NIM / Z.ai |
| **3** | **Image Studio Agent** | Prompt enhancer, aspect/style controls, private R2 gallery, Report/Takedown | Cloudflare FLUX / Runware / Pollinations / BigModel / Agnes |
| **4** | **Video Studio Agent** | Idempotent async queue, script enhancer, 4-frame Storyboard Fallback | BigModel / Alibaba Wan (Free Quota Only) / Agnes / Fallback |
| **5** | **Data & Excel Analyst Agent** | ClamAV-scanned `.csv`/`.xlsx`, schema profiling, air-gapped Python/Pandas | Gemini 3.8 Flash / Groq / Z.ai / OpenRouter (tool-capable) |
| **6** | **Deep Research & Document (RAG)** | ClamAV-scanned PDF/DOCX/TXT, tenant-isolated `pgvector`, page-cited synthesis | Gemini 3.8 Flash (1M) / Z.ai (200K) / Cohere + Embed/Rerank |
| **7** | **Voice & Audio Studio Agent** | STT (transcript + action items) & TTS (MP3/WAV across English & Indic voices) | Groq Whisper / Deepgram / AssemblyAI / Gradium / Sarvam AI |
| **8** | **Council / Consensus Agent** | Parallel fan-out to 3 distinct free providers + 4th Judge synthesis | Parallel `[Groq, Gemini, Z.ai]` -> Highest-scoring healthy Judge |

---

## Late-2026 Verified Provider Strategy

- **Tier 1 (Mandatory Starter Pack — Pick 2 of 3, ~2 min, no credit card):** Google AI Studio (Gemini), Groq (GroqCloud), OpenRouter (`:free`).
- **Tier 2 (Power Pack + Overflow):** Cloudflare Workers AI, Z.ai (Zhipu Int'l), NVIDIA NIM, plus opt-in Zero-Key Overflow Pool (Kilo Code Gateway & OVHcloud AI Endpoints).
- **Tier 3 (Modality & Regional Specialists):** Deepgram, AssemblyAI, Gradium, Sarvam AI, Cohere Trial, Jina AI, Pollinations.ai, Runware, Agnes AI, BigModel Mainland, Alibaba Cloud Model Studio SG (mandatory *Free Quota Only* modal).
- **Tier 4 (Opt-In Paid Escalation):** Anthropic, OpenAI, DeepSeek Official, Paid Gemini/OpenRouter (never invoked unless explicitly enabled).

---

## Zero-Trust Security Highlights

- **Envelope Encryption:** Non-exportable KMS root key + per-user 256-bit DEK + AES-256-GCM bound via `AAD = user_id || provider_id || key_id` + `key_version` + one-click crypto-shredding.
- **Write-Only Key API:** Plaintext keys live in memory strictly for a single outbound HTTP call. No "Reveal Key" endpoint; global log & Sentry `before_send` scrubbing.
- **Strict Network & Tenant Isolation:** Separate `key-broker/` service with no public ingress, PostgreSQL Row-Level Security (RLS) + least-privilege DB roles, Key-to-Host binding, and SSRF/DNS-rebinding defenses for custom providers.
- **Artifact & File Safety:** Separate-origin `usercontent.<domain>` iframe sandbox and R2 quarantine + ClamAV malware scanning before signed URL access.

---

## Monorepo Layout

```text
velqora/
├── .antigravityrules        # Mandatory engineering & security constitution
├── PROJECT_CONTEXT.md       # Executive onboarding brief
├── registry/                # Signed late-2026 provider catalog, schemas & feature flags
├── docs/                    # Architecture, STRIDE threat model, OpenAPI v1, ADRs 001-004, Sprint Board
├── web/                     # Next.js 15 TypeScript + Tailwind frontend skeleton
├── api/                     # FastAPI Core Gateway & Alembic migrations skeleton
├── key-broker/              # Isolated internal-only KMS envelope encryption service
├── mock-server/             # Deterministic OpenAI-compat failure simulator (429/401/503/TTFT/stream errors)
├── infra/                   # Docker Compose local stack, Postgres RLS/role init, k6 placeholder
└── tests/                   # Unit, contract, security, and E2E test suites
```

---

## Quick Start (Local Development)

```bash
# 1. Start PostgreSQL (pgvector), Redis, Mock Provider Server, API, and isolated Key Broker
make up

# 2. Validate model registry schemas & egress allowlist
make validate-registry

# 3. Run linters and syntax/test checks
make lint
make test
```

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`CONTRIBUTING.md`](CONTRIBUTING.md) for engineering workflows and Track 1–4 ownership.
