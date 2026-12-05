/**
 * Typed Provider Catalog driving both the Onboarding Wizard and the Hub Power Meter.
 * Adding a provider requires only updating this config—no wizard/meter component rewrites.
 */

import type { KeyMetadata } from "@/lib/api/types";

export interface ProviderWarning {
  severity: "info" | "caution";
  title: string;
  body: string;
}

export interface ProviderDefinition {
  id: string;
  name: string;
  shortName: string;
  tier: 1 | 2;
  mandatoryStarter: boolean;
  termBadge: string;
  capabilitiesUnlocked: string[];
  guideSteps: string[];
  warnings: ProviderWarning[];
  billingCutoffNote: string;
  docsUrl: string;
  keyPlaceholder: string;
  diagramCaption: string;
}

export const REQUIRED_TIER1_KEYS = 2;

export const PROVIDER_CATALOG: readonly ProviderDefinition[] = [
  {
    id: "google_ai_studio",
    name: "Google AI Studio (Gemini)",
    shortName: "Google AI Studio",
    tier: 1,
    mandatoryStarter: true,
    termBadge: "Training Warning outside EEA/UK/CH",
    capabilitiesUnlocked: [
      "1M+ Long-Context Chat",
      "Vision & Document Understanding",
      "Deep Research Embeddings",
    ],
    guideSteps: [
      "Open Google AI Studio and sign in with your Google account.",
      "Click 'Get API key' in the left navigation bar, then choose 'Create API key'.",
      "Copy the generated key (starts with AIza...) and paste it below.",
    ],
    warnings: [
      {
        severity: "caution",
        title: "Data-Training Notice (Outside EEA/UK/CH)",
        body: "Google AI Studio's free tier may use prompts for model improvement outside the EEA, UK, and Switzerland. Toggle Privacy Shield ON in VELQORA to exclude training-enabled free endpoints.",
      },
    ],
    billingCutoffNote:
      "Free tier requires no credit card and hard-stops at daily quota limits. Do not link a Cloud Billing account unless you intend to enable paid usage.",
    docsUrl: "https://aistudio.google.com/app/apikey",
    keyPlaceholder: "AIzaSy...",
    diagramCaption:
      "Google AI Studio -> Left Menu: 'Get API key' -> 'Create API key' -> Copy",
  },
  {
    id: "groq",
    name: "Groq Cloud",
    shortName: "Groq",
    tier: 1,
    mandatoryStarter: true,
    termBadge: "Zero Training",
    capabilitiesUnlocked: [
      "Ultra-Fast General Chat",
      "Sub-Second Intent Routing",
      "Whisper Voice Transcription",
    ],
    guideSteps: [
      "Open GroqCloud Console and create or sign in to a free account.",
      "Navigate to 'API Keys' and click 'Create API Key'.",
      "Name the key 'VELQORA', copy the key (starts with gsk_...), and paste it below.",
    ],
    warnings: [
      {
        severity: "info",
        title: "Zero-Training Free Tier",
        body: "Groq does not train on API prompts. Free keys enforce per-minute (RPM/TPM) limits that VELQORA automatically cools down and fails over around.",
      },
    ],
    billingCutoffNote:
      "Groq's free developer tier does not bill automatically; requests return HTTP 429 once free quota is reached.",
    docsUrl: "https://console.groq.com/keys",
    keyPlaceholder: "gsk_...",
    diagramCaption:
      "Groq Console -> 'API Keys' -> 'Create API Key' -> Copy gsk_ key",
  },
  {
    id: "openrouter",
    name: "OpenRouter (:free)",
    shortName: "OpenRouter (:free)",
    tier: 1,
    mandatoryStarter: true,
    termBadge: "Free Quota Only + Rate Limits",
    capabilitiesUnlocked: [
      "Multi-Model Failover Pool",
      "Coding & Reasoning Models",
      "Council Consensus Diversity",
    ],
    guideSteps: [
      "Sign in to OpenRouter and open 'Keys' under your account menu.",
      "Click 'Create Key', set an optional $0 credit limit, and copy the key (starts with sk-or-v1-...).",
      "Paste the key below and run Test Key to confirm connectivity.",
    ],
    warnings: [
      {
        severity: "caution",
        title: "OpenRouter :free Rate & Usage Limits",
        body: "OpenRouter ':free' routes enforce strict daily and per-minute caps and may share anonymized prompts with free upstream model hosts depending on your OpenRouter privacy settings.",
      },
    ],
    billingCutoffNote:
      "Leave your OpenRouter credit balance at $0 (or set a $0 key credit limit) so only ':free' models execute with zero surprise spend.",
    docsUrl: "https://openrouter.ai/keys",
    keyPlaceholder: "sk-or-v1-...",
    diagramCaption:
      "OpenRouter -> Account Menu -> 'Keys' -> 'Create Key' ($0 limit) -> Copy",
  },
  {
    id: "cloudflare_workers_ai",
    name: "Cloudflare Workers AI",
    shortName: "Cloudflare AI",
    tier: 2,
    mandatoryStarter: false,
    termBadge: "Zero Training",
    capabilitiesUnlocked: [
      "FLUX Image Generation",
      "Edge Rate-Limit Failover",
      "10,000 Free Neurons / Day",
    ],
    guideSteps: [
      "Open the Cloudflare Dashboard and go to AI -> Workers AI -> Use REST API.",
      "Create a scoped Workers AI API Token and paste it into VELQORA.",
    ],
    warnings: [],
    billingCutoffNote:
      "Free tier includes 10,000 Neurons/day; set a billing alert or keep Workers AI on the Free plan to prevent overage charges.",
    docsUrl: "https://dash.cloudflare.com/",
    keyPlaceholder: "cf_...",
    diagramCaption:
      "Cloudflare Dashboard -> AI -> Workers AI -> Create API Token",
  },
  {
    id: "nvidia_nim",
    name: "NVIDIA NIM",
    shortName: "NVIDIA NIM",
    tier: 2,
    mandatoryStarter: false,
    termBadge: "Prototyping Only",
    capabilitiesUnlocked: [
      "High-Capacity Coding Failover",
      "Vision & Multimodal Backup",
    ],
    guideSteps: [
      "Sign in to build.nvidia.com and open any NIM model card.",
      "Click 'Get API Key', copy the nvapi-... token, and paste it into VELQORA.",
    ],
    warnings: [
      {
        severity: "info",
        title: "Prototyping Credits",
        body: "NVIDIA NIM developer keys are intended for prototyping and automatically stop when free trial credits are consumed.",
      },
    ],
    billingCutoffNote:
      "No credit card is charged automatically on the free developer tier.",
    docsUrl: "https://build.nvidia.com/",
    keyPlaceholder: "nvapi-...",
    diagramCaption: "build.nvidia.com -> Model Card -> 'Get API Key' -> Copy nvapi-",
  },
] as const;

export const TIER1_PROVIDERS = PROVIDER_CATALOG.filter(
  (p) => p.tier === 1 && p.mandatoryStarter
);

export const TIER2_PROVIDERS = PROVIDER_CATALOG.filter((p) => p.tier === 2);

export interface Tier1GateStatus {
  activeTier1Count: number;
  requiredTier1Count: number;
  remainingCount: number;
  isUnlocked: boolean;
  configuredTier1Ids: string[];
  configuredTier2Ids: string[];
  powerPercent: number;
}

export function normalizeProviderId(providerId: string): string {
  switch (providerId) {
    case "google-ai-studio":
      return "google_ai_studio";
    case "openrouter-free":
      return "openrouter";
    case "cloudflare-workers-ai":
      return "cloudflare_workers_ai";
    case "nvidia-nim":
      return "nvidia_nim";
    default:
      return providerId;
  }
}

const PROVIDER_DISPLAY_NAMES: Record<string, string> = {
  "google-ai-studio": "Google AI Studio",
  google_ai_studio: "Google AI Studio",
  groq: "Groq",
  "openrouter-free": "OpenRouter (:free)",
  openrouter: "OpenRouter (:free)",
  "cloudflare-workers-ai": "Cloudflare Workers AI",
  cloudflare_workers_ai: "Cloudflare Workers AI",
  zai: "Z.ai",
  "nvidia-nim": "NVIDIA NIM",
  nvidia_nim: "NVIDIA NIM",
  "cohere-trial": "Cohere Trial",
  "sarvam-ai": "Sarvam AI",
  anthropic: "Anthropic",
  openai: "OpenAI",
  "deepseek-official": "DeepSeek",
  "google-gemini-paid": "Google Gemini (Paid)",
  "openrouter-paid": "OpenRouter (Paid)",
};

export function getProviderDisplayName(providerId: string): string {
  return PROVIDER_DISPLAY_NAMES[providerId] ?? providerId;
}

export function getTier1GateStatus(keys: readonly KeyMetadata[]): Tier1GateStatus {
  const activeProviderIds = new Set(
    keys
      .filter((k) => k.status === "active")
      .map((k) => normalizeProviderId(k.provider_id))
  );

  const configuredTier1Ids = TIER1_PROVIDERS.filter((p) =>
    activeProviderIds.has(normalizeProviderId(p.id))
  ).map((p) => p.id);

  const configuredTier2Ids = TIER2_PROVIDERS.filter((p) =>
    activeProviderIds.has(normalizeProviderId(p.id))
  ).map((p) => p.id);

  const activeTier1Count = configuredTier1Ids.length;
  const isUnlocked = activeTier1Count >= REQUIRED_TIER1_KEYS;
  const remainingCount = Math.max(0, REQUIRED_TIER1_KEYS - activeTier1Count);

  // Power meter: 70% weight from Tier 1 (3 starter providers), 30% weight from Tier 2 additions
  const tier1Share = Math.min(1, activeTier1Count / TIER1_PROVIDERS.length) * 70;
  const tier2Share =
    TIER2_PROVIDERS.length > 0
      ? Math.min(1, configuredTier2Ids.length / TIER2_PROVIDERS.length) * 30
      : 0;
  const powerPercent = Math.round(tier1Share + tier2Share);

  return {
    activeTier1Count,
    requiredTier1Count: REQUIRED_TIER1_KEYS,
    remainingCount,
    isUnlocked,
    configuredTier1Ids,
    configuredTier2Ids,
    powerPercent,
  };
}
