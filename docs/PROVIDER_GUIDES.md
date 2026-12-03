# VELQORA — Non-Technical Provider Onboarding Guides

> **Document Owner:** Track 3 (Web Workspace & Onboarding) + Track 4 (Docs)
> **Purpose:** Friendly, step-by-step wizard copy displayed inside the 2-minute API Key Onboarding Wizard and Settings Vault.

---

## Hub Power Meter Milestones

1. **Starter Unlock (2 of 3 Tier 1 Keys):** Unlocks General Chat, Code & Architecture, Deep Research, and Council Consensus (~2 minutes, **zero credit card required**).
2. **Power Pack (Tier 2):** Unlocks Image Studio (`flux-1-schnell` / `FLUX.2`) and virtually unlimited Auto Mode failover.
3. **Multimodal Specialist (Tier 3):** Unlocks high-accuracy Voice STT/TTS, Indic languages, high-volume embeddings/rerank, and native Video generation.
4. **Power Escalation (Tier 4, Optional):** Opt-in paid keys used only when explicitly toggled.

---

## Tier 1 — Mandatory Starter Pack (Pick at Least 2 of 3)

### 1. Google AI Studio (Gemini)
- **Signup URL:** `https://aistudio.google.com/`
- **Credit Card Required:** No
- **Quota Summary:** Recurring console quotas (1M context on `gemini-3.8-flash`)
- **UI Terms Badge:** `Training Warning outside EEA/UK/CH`
- **Wizard Steps:**
  1. Sign in with a Google account at Google AI Studio.
  2. Click **Get API key** -> **Create API key** -> select a project.
  3. Copy the key (starts with `AIza...`) and paste it into VELQORA's Add Key modal.
  4. VELQORA automatically respects Privacy Shield: if Privacy Shield is ON and you are outside EEA/UK/CH, Auto Mode skips free Gemini endpoints.

### 2. Groq (GroqCloud)
- **Signup URL:** `https://console.groq.com/`
- **Credit Card Required:** No
- **Quota Summary:** 30 RPM / 1K RPD / 200K TPD + 8 hrs/day Whisper STT
- **UI Terms Badge:** `Zero Training • Commercial OK`
- **Wizard Steps:**
  1. Create a free account at Groq Console.
  2. Open **API Keys** -> **Create API Key** and name it `VELQORA`.
  3. Copy the key (`gsk_...`) and paste into VELQORA.

### 3. OpenRouter (`:free` Tier)
- **Signup URL:** `https://openrouter.ai/`
- **Credit Card Required:** No (50 RPD free; 1K RPD if \$10 optional top-up)
- **Quota Summary:** 20 RPM / 50 RPD across rotating `:free` DeepSeek, Qwen, GLM, Nemotron, Gemma models
- **UI Terms Badge:** `Upstream Terms Vary`
- **Wizard Steps:**
  1. Sign in at OpenRouter and navigate to **Keys** -> **Create Key**.
  2. Leave credit limit blank for free-only usage (`:free` models cost \$0).
  3. Paste the `sk-or-v1-...` key into VELQORA.

---

## Tier 2 — Power Pack (Images & Infinite Failover)

### 4. Cloudflare Workers AI
- **Signup URL:** `https://dash.cloudflare.com/`
- **Credit Card Required:** No
- **Quota Summary:** 10,000 Neurons/day (~173 FLUX images/day), hard stop (no surprise bills)
- **UI Terms Badge:** `Zero Training • Commercial OK`
- **Wizard Steps:** Create a Cloudflare account -> **My Profile -> API Tokens -> Create Token** using the **Workers AI** template -> paste Account ID + API Token into VELQORA.

### 5. Z.ai (Zhipu International)
- **Signup URL:** `https://z.ai/`
- **Credit Card Required:** No (no phone required)
- **Quota Summary:** Unlimited \$0/token on `glm-4.7-flash` (200K ctx) & `glm-4.6v-flash` (~1 concurrent request)
- **UI Terms Badge:** `Zero Training`
- **Wizard Steps:** Register at Z.ai -> **API Keys** -> generate key and paste into VELQORA.

### 6. NVIDIA NIM (Build)
- **Signup URL:** `https://build.nvidia.com/`
- **Credit Card Required:** No
- **Quota Summary:** ~40 RPM across 100+ open models
- **UI Terms Badge:** `Prototyping / Non-Production Only`
- **Wizard Steps:** Sign in to NVIDIA Build -> select any NIM model -> click **Get API Key** (`nvapi-...`) -> paste into VELQORA.

### 7. Zero-Key Overflow Pool (Opt-In)
- **Providers:** Kilo Code Gateway (`200 req/hr/IP`) & OVHcloud AI Endpoints (`2 RPM/IP`, EU).
- **Activation:** No key required. Toggle **Allow Zero-Key Overflow** in Settings so VELQORA falls back cleanly if all your personal keys hit `429`.

---

## Tier 3 — Modality & Regional Specialist Pack

- **Deepgram** (`https://console.deepgram.com/`): \$200 non-expiring credit for Nova-3 STT & Aura-2 TTS.
- **AssemblyAI** (`https://www.assemblyai.com/`): \$50 credit for Universal-2 STT.
- **Gradium** (`https://gradium.ai/`): 20K recurring TTS credits/month (5 languages + voice cloning).
- **Sarvam AI** (`https://dashboard.sarvam.ai/`): INR 100 universal credit for Indic LLMs, STT, TTS & translation.
- **Cohere Trial** (`https://dashboard.cohere.com/`): 1,000 calls/month (`Non-Commercial Only` badge).
- **Jina AI** (`https://jina.ai/`): 10M embedding tokens, 500 RPM.
- **Pollinations.ai** (`https://pollinations.ai/`): Free image generation endpoint.
- **Runware** (`https://runware.ai/`): \$2 business-email credit for fast image generation.
- **Agnes AI** (`https://agnes.ai/`): `agnes-image-2.1-flash` and limited-time `agnes-video-2.5-flash`.
- **BigModel Mainland** (`https://open.bigmodel.cn/`): `cogview-3-flash` & `cogvideox-flash` (*CN account/phone required*).
- **Alibaba Cloud Model Studio (Singapore)** (`https://modelstudio.console.alibabacloud.com/`): 1,650 video sec / 2,000 images / 1M tokens.
  > **Mandatory Billing-Cutoff Warning:** Card verification may be required by Alibaba Cloud. Before saving this key, VELQORA requires checking the **"Enable Free Quota Only + Card Terms"** acknowledgment modal and reminds you to enable **"Free Quota Only"** inside Alibaba's console so traffic halts rather than billing once free quota finishes.
- **BytePlus ModelArk (Singapore — Phase 2 Buffer):** Similarly gated behind a mandatory **"Free Tokens Only"** cutoff warning modal.

---

## Tier 4 — Optional Paid Power Keys ("Zero-Burn Escalation")

- **Anthropic** (`https://console.anthropic.com/`), **OpenAI** (`https://platform.openai.com/`), **DeepSeek Official** (`https://platform.deepseek.com/`), **Paid Gemini / OpenRouter**.
- **Safety Guarantee:** Tier 4 keys remain dormant unless you explicitly toggle **"Allow Paid Escalation"** or select a Tier 4 model manually.
