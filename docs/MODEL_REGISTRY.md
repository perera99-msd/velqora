# VELQORA — Signed Model Registry & Provider Governance

> **Document Owner:** Track 2 (Gateway) + Track 1 (Security)
> **Files:** `registry/models.json`, `registry/egress-allowlist.json`, `registry/feature-flags.json`, `registry/schema/*.json`

---

## 1. Capability Tag Taxonomy

Every model in `registry/models.json` declares a strict subset of these 12 canonical tags:

| Tag | Meaning | Primary Consumer Agents |
| :--- | :--- | :--- |
| `text` | General text generation & instruction following | General Chat, Code, Data, RAG, Council |
| `coding` | Software engineering, diffs, structured code synthesis | Code & Architecture, Data Analyst |
| `vision_in` | Multimodal image/screenshot understanding | General Chat (media), Code (UI debug) |
| `long_context` | Large context window (`>= 128K` tokens) | Deep Research (RAG), Code |
| `tool_calling` | Reliable JSON/function calling | Data Analyst, Smart Orchestrator |
| `image_gen` | Text-to-image generation | Image Studio, Video Storyboard Fallback |
| `video_gen` | Text/image-to-video generation | Video Studio |
| `stt` | Speech-to-Text transcription | Voice & Audio Studio |
| `tts` | Text-to-Speech audio synthesis | Voice & Audio Studio |
| `embeddings` | Dense vector generation for `pgvector` | Deep Research (RAG) |
| `rerank` | Cross-encoder document reranking | Deep Research (RAG) |
| `safety` | Prompt-guard / content safety classification | Gateway Guardrails |

---

## 2. Verified Late-2026 Provider Tiers

### Tier 1 — Mandatory Starter Pack (Pick at least 2 of 3)
1. **Google AI Studio (`google-ai-studio`):** `gemini-3.8-flash` (1M ctx), `gemini-4-hydrogen`, `gemini-3.5-flash-lite`, `gemma-4`, Gemini Embeddings, `gemini-3.5-transcribe`. *Badge:* Recurring console quotas; Training Warning outside EEA/UK/CH.
2. **Groq (`groq`):** `openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b` (Vision), `whisper-large-v3-turbo` (STT), `orpheus-v1-english` (TTS), Prompt Guard. *Badge:* 30 RPM / 1K RPD / 200K TPD; 8 hrs/day STT; Zero Training • Commercial OK.
3. **OpenRouter Free (`openrouter-free`):** Rotating `:free` catalog (DeepSeek, Qwen, GLM, Nemotron, Gemma, MiniMax, ERNIE). *Badge:* 20 RPM / 50 RPD (1K RPD after \$10 top-up); Upstream Terms Vary.

### Tier 2 — Encouraged Power Pack & Overflow Pool
4. **Cloudflare Workers AI (`cloudflare-workers-ai`):** Images (`flux-1-schnell`, FLUX.2, SDXL) + Text (`gpt-oss-120b`, `llama-3.3-70b-instruct-fp8-fast`, Qwen3, GLM-4.7-Flash). 10,000 Neurons/day hard stop; Zero Training • Commercial OK.
5. **Z.ai (`zai`):** `glm-4.7-flash` (200K ctx, thinking/tools), `glm-4.6v-flash` (vision/video/file input). Unlimited \$0/token, no card/phone; ~1 concurrent req; Zero Training.
6. **NVIDIA NIM (`nvidia-nim`):** 100+ open models (DeepSeek, Qwen, Llama, GLM, Kimi, Step-5-Preview, Whisper). ~40 RPM; Prototyping / Non-Production Only badge.
7. **Zero-Key Overflow Pool (`overflow`):** Opt-in emergency overflow only when all user keys return `429` — **Kilo Code Gateway** (`kilo-auto/free`, 200 req/hr/IP) & **OVHcloud AI Endpoints** (2 RPM/IP, EU).

### Tier 3 — Modality & Regional Specialist Pack (Feature-Flagged)
- **Voice:** Deepgram (`$200` non-expiring credit — Nova-3 & Aura-2), AssemblyAI (`$50` credit — Universal-2), Gradium (20K TTS credits/mo, 5 languages + cloning), Sarvam AI (INR 100 universal credit — Indic LLMs, STT, TTS, translation).
- **Embeddings & Rerank:** Cohere Trial (1,000 calls/mo — *Non-Commercial Only* badge; native `/v2` adapter), Jina AI (10M embedding tokens, 500 RPM).
- **Video & Secondary Image:** Pollinations.ai, Runware (`$2` business-email credit), Agnes AI (`agnes-image-2.1-flash`, `agnes-video-2.5-flash`), BigModel Mainland (`cogview-3-flash`, `cogvideox-flash` — CN account/phone), Alibaba Cloud Model Studio SG (1,650 video sec / 2,000 images / 1M tokens — gated behind mandatory *"Enable Free Quota Only + Card Terms"* modal).

### Tier 4 — Optional Paid Power Keys ("Zero-Burn Escalation")
- **Anthropic (Claude)**, **OpenAI (GPT / Codex)**, **DeepSeek Official**, **Paid Gemini (`google-gemini-paid`)**, **Paid OpenRouter (`openrouter-paid`)**. Strictly opt-in: Auto Mode NEVER invokes Tier 4 unless *"Allow Paid Escalation"* is enabled or explicitly chosen.

### Phase 2 Config-Driven Buffers (Planned Future Registry Additions)
BazaarLink (Taiwan), Runcrate (GitHub 30d+), Gonka Broker (SMS), AxForge, Tencent TokenHub (SG), BytePlus ModelArk (SG — *Free Tokens Only*), ModelScope (CN KYC).

### Explicitly Excluded (Retired or Paywalled as of Late 2026)
**Never integrate as free tiers:** GitHub Models (retired July 30, 2026), Cerebras (card-gated trial since Oct 2026), Hugging Face Inference (free monthly credits ended Nov 2026), Hume AI (retired Nov 2026), and unconfirmed/conflicting SambaNova & Mistral free tiers (users may connect custom endpoints via the SSRF-hardened Custom Provider slot).

---

## 3. Signed Governance, Egress Allowlist & Provider Canary

- **Egress Allowlist Invariant:** Every `base_url` in `registry/models.json` MUST use `https://` and match an entry in `registry/egress-allowlist.json`.
- **CI & Review Gate:** Any change under `registry/**` triggers `.github/workflows/registry-validate.yml` and requires approval from both `@velqora/track-1-security` and `@velqora/track-2-gateway`. Releases are cryptographically signed (`signature_metadata`).
- **Scheduled Provider Canary (Sprint 6):** Automated cron job runs every 6–12 hours using dedicated non-production canary keys to probe every registry model, measure TTFT/TPS latency, detect silent deprecations (`410`/`404`), and update the public Provider Status Page.
