# VELQORA — Specialized Agent Specifications (8 Bots)

> **Document Owner:** Track 2 (Gateway & Agents) + Track 3 (Web Studios)
> **Feature Flags:** Every agent is gated independently in `registry/feature-flags.json`.

---

## 1. Agent Matrix

| # | Agent & Flag Key | Capabilities & Studio UX | Required Capability Tags | Default Auto Failover Chain | Max Hops |
| :-: | :--- | :--- | :--- | :--- | :-: |
| **1** | **General Chat & Smart Orchestrator** (`general_chat`) | Multi-turn chat, file/image Q&A, sub-150ms automatic intent redirection to specialist agents with inline rich-card previews | `text` (+ `vision_in` if media attached) | `groq/openai/gpt-oss-120b` -> `google-ai-studio/gemini-3.8-flash` -> `openrouter-free` -> `cloudflare-workers-ai/@cf/openai/gpt-oss-120b` -> `zai/glm-4.7-flash` | 4 |
| **2** | **Code & Architecture Agent** (`code_architect`) | Code generation, refactoring, debugging, PR/security review, diff viewer, Live Artifact Preview on separate-origin `usercontent.<domain>` `<iframe>` | `text`, `coding` | `google-ai-studio/gemini-3.8-flash` -> `openrouter-free` (DeepSeek/Qwen) -> `groq/openai/gpt-oss-120b` -> `nvidia-nim` -> `zai/glm-4.7-flash` (Paid escalation: Claude / Codex) | 4 |
| **3** | **Image Studio Agent** (`image_studio`) | LLM Prompt Enhancer, aspect ratio & style controls, private R2 generation gallery, variations, built-in Report / Content Takedown action | `image_gen` (strict) | `cloudflare-workers-ai/flux-1-schnell` -> `cloudflare-workers-ai/flux-2-or-sdxl` -> `runware` / `pollinations` -> `bigmodel-cn/cogview-3-flash` / `agnes-ai/agnes-image-2.1-flash` | 3 |
| **4** | **Video Studio Agent** (`video_studio`) | Idempotent async job queue (`submit -> poll -> progress UI -> player/download`), script enhancer, **4-frame Image Studio Storyboard Fallback** if no video key exists, Report/Takedown | `video_gen` (strict; falls back to `image_gen` storyboard) | `bigmodel-cn/cogvideox-flash` -> `alibaba-model-studio-sg/wan` (Free Quota Only) -> `agnes-ai/agnes-video-2.5-flash` -> Paid OpenRouter Videos -> **Storyboard Fallback** | 3 |
| **5** | **Data & Excel Analyst Agent** (`data_analyst`) | ClamAV-scanned `.csv`/`.xlsx` upload, schema profiling, air-gapped gVisor/Firecracker Python/Pandas execution, interactive charts, downloadable cleaned `.xlsx` | `text`, `coding`, `tool_calling` | `google-ai-studio/gemini-3.8-flash` -> `groq/openai/gpt-oss-120b` -> `zai/glm-4.7-flash` -> `openrouter-free` (tool-capable) | 3 |
| **6** | **Deep Research & Document (RAG) Agent** (`deep_research_rag`) | ClamAV-scanned PDF/DOCX/TXT ingestion, tenant-isolated `pgvector` indexing (`user_id` + RLS), page-cited synthesis, multi-document comparison | `text`, `long_context` + `embeddings` | **LLM:** `google-ai-studio/gemini-3.8-flash` (1M) -> `zai/glm-4.7-flash` (200K) -> `cohere-trial/command-a`. **Embed/Rerank:** Gemini Embeddings -> Jina v5 -> Cohere Embed/Rerank | 3 |
| **7** | **Voice & Audio Studio Agent** (`voice_audio_studio`) | **STT:** Audio upload -> transcript + summary + action items. **TTS:** Script -> downloadable MP3/WAV across English & Indic/multilingual voices | `stt` or `tts` (strict per sub-mode) | **STT:** `groq/whisper-large-v3-turbo` -> `deepgram/nova-3` -> `assemblyai/universal-2` -> `google-ai-studio/gemini-3.5-transcribe`. **TTS:** `groq/orpheus-v1-english` -> `gradium` -> `deepgram/aura-2` -> `sarvam-ai/bulbul` | 3 |
| **8** | **Council / Consensus Agent** (`council_consensus`) | Parallel fan-out of one prompt to 3 distinct free providers simultaneously, side-by-side comparison cards, and a 4th Judge synthesis | `text` (min 2 active providers required) | **Parallel:** `[groq/openai/gpt-oss-120b, google-ai-studio/gemini-3.8-flash, zai/glm-4.7-flash]` -> **Judge:** highest-scoring healthy model | 2 per lane |

---

## 2. General Chat Smart Redirection Behavior

1. **Sub-150ms Intent Classifier:** Deterministic file-extension/MIME rules + keyword patterns + lightweight fallback classifier detect requests targeting `image_gen`, `video_gen`, `data_analysis`, or `audio_stt` / `audio_tts`.
2. **Inline Delegation:** General Chat executes the specialist workflow directly via SSE `redirect` event and embeds the specialist output card inline with an **"Open in [Studio Name] ->"** button.
3. **Missing-Key Upsell Card:** If the user lacks a compatible provider for the delegated modality, the UI renders an inline guided card linking directly into the 2-minute setup wizard for the recommended free provider.

---

## 3. Strict Compatibility Guard (Manual Mode)

If a user explicitly selects an incompatible model in Manual Mode (for example, routing a text-only LLM in Image Studio or attaching an image to a model without `vision_in`):

- **Gateway Blocks Before Outbound HTTP:** Zero external API calls are made.
- **Deterministic Error Payload (`HTTP 422`):**
  ```json
  {
    "error": {
      "code": "INCOMPATIBLE_MODEL",
      "message": "Selected model 'openai/gpt-oss-120b' lacks required capability: image_gen.",
      "missing_capabilities": ["image_gen"],
      "compatible_models": ["cloudflare-workers-ai/@cf/black-forest-labs/flux-1-schnell"],
      "auto_mode_available": true
    }
  }
  ```

---

## 4. Mandatory Studio UI State Coverage (Track 3)

Every one of the 8 agents MUST implement all three states in Light & Dark modes with WCAG 2.1 AA semantics:

| Agent | Empty State | Loading / Streaming State | Error / Interrupted State |
| :--- | :--- | :--- | :--- |
| **General Chat** | Starter prompt chips + active Starter Key status pill | Streaming token cursor + ARIA live region + Cancel button | Mid-stream recovery banner (`Continue with Another Model` / `Retry from Scratch`) |
| **Code & Architecture** | Language/repo prompt starters + Artifact Sandbox badge | Streaming diff/code skeleton + Cancel button | Recovery banner + syntax fallback if artifact preview fails |
| **Image Studio** | Aspect/style presets + image key meter | Skeleton canvas + prompt-enhancer indicator | Moderation/provider error card + Retry on next image provider |
| **Video Studio** | Script starter + quota/billing badge + Storyboard fallback notice | Idempotent job progress bar + polling status (`queued`/`running`) | Timeout/error recovery + one-click 4-frame Storyboard Fallback |
| **Data & Excel Analyst** | Dropzone (`.csv`/`.xlsx`) + air-gapped sandbox guarantee | ClamAV scan badge -> Sandbox executing spinner | Quarantine rejection reason or Python runtime trace + retry |
| **Deep Research (RAG)** | Multi-file dropzone (`.pdf`/`.docx`/`.txt`) + RLS privacy notice | ClamAV scan -> chunk/embed progress -> cited stream | Embedding quota error + alternative embedder switch |
| **Voice & Audio Studio** | STT upload / TTS script composer + voice selector | Upload/transcode waveform + TTS synthesis progress | Audio format/duration error or fallback STT/TTS provider |
| **Council / Consensus** | Multi-perspective starter chips + active provider count check (`>= 2`) | 3 parallel streaming columns + Judge pending skeleton | Partial panel degradation notice if 1 of 3 lanes fails; Judge still runs on `>= 2` |
