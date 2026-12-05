/**
 * VELQORA's 8 specialized agent modes aligned with backend AutoRouter profiles.
 */

export type AgentModeId =
  | "general"
  | "coding"
  | "deep_research"
  | "data_analyst"
  | "vision"
  | "image_studio"
  | "voice_studio"
  | "council";

export interface AgentModeDefinition {
  id: AgentModeId;
  name: string;
  shortName: string;
  capabilities: string;
  description: string;
  starters: readonly string[];
}

export const AGENT_MODES: readonly AgentModeDefinition[] = [
  {
    id: "general",
    name: "General Chat & Orchestrator",
    shortName: "General Chat",
    capabilities: "text • tool_calling • fast routing",
    description:
      "Balanced everyday assistant with automatic rate-limit failover across your connected keys.",
    starters: [
      "Summarize the pros and cons of zero-trust BYOK architectures.",
      "Draft a crisp sprint update with key risks and next milestones.",
    ],
  },
  {
    id: "coding",
    name: "Code & Architecture",
    shortName: "Coding",
    capabilities: "text • coding • tool_calling",
    description:
      "Prioritizes coding-capable models and large context windows for implementation, refactoring, and review.",
    starters: [
      "Write a TypeScript SSE parser with AbortController support.",
      "Review an async FastAPI route for race conditions and error handling.",
    ],
  },
  {
    id: "deep_research",
    name: "Deep Research & RAG",
    shortName: "Deep Research",
    capabilities: "long_context (200K–1M) • synthesis",
    description:
      "Favors high-context models for multi-source analysis, literature synthesis, and structured citations.",
    starters: [
      "Compare envelope encryption patterns with cloud KMS vs HSM keys.",
      "Break down trade-offs between PostgreSQL RLS and app-layer tenant filters.",
    ],
  },
  {
    id: "data_analyst",
    name: "Data & Excel Analyst",
    shortName: "Data Analyst",
    capabilities: "text • coding • structured reasoning",
    description:
      "Targets high-precision reasoning models for SQL queries, formulas, schemas, and metric breakdowns.",
    starters: [
      "Write a PostgreSQL window query to compute 7-day rolling retention.",
      "Design a CSV validation checklist before loading financial rows.",
    ],
  },
  {
    id: "vision",
    name: "Vision & Multimodal",
    shortName: "Vision",
    capabilities: "vision_in • 128K+ context",
    description:
      "Routes exclusively to vision-capable models when inspecting UI layouts, diagrams, and documents.",
    starters: [
      "List WCAG 2.1 AA accessibility checks for a dark/light split dashboard.",
      "Describe how to extract structured JSON fields cleanly from receipts.",
    ],
  },
  {
    id: "image_studio",
    name: "Image Studio",
    shortName: "Image Studio",
    capabilities: "prompt craft • visual direction",
    description:
      "Crafts detailed composition prompts, aspect-ratio specs, and negative prompts for image pipelines.",
    starters: [
      "Write a clean isometric technical illustration prompt for a vault node.",
      "Refine a product hero shot prompt with balanced lighting and zero text.",
    ],
  },
  {
    id: "voice_studio",
    name: "Voice & Audio Studio",
    shortName: "Voice Studio",
    capabilities: "low-latency TTFT • speech scripts",
    description:
      "Optimizes for minimal time-to-first-token to script voiceovers, dialogues, and narration cleanly.",
    starters: [
      "Draft a concise 30-second product walkthrough script in plain English.",
      "Format a natural customer-support IVR greeting with clear pauses.",
    ],
  },
  {
    id: "council",
    name: "Council / Consensus",
    shortName: "Council",
    capabilities: "multi-perspective reasoning • 128K+",
    description:
      "Selects strong multi-step reasoning models to weigh competing options and surface balanced verdicts.",
    starters: [
      "Argue both sides of SSR vs client-side SSE streaming in Next.js 15.",
      "Evaluate build vs buy options for distributed rate limiting in Redis.",
    ],
  },
] as const;

export function getAgentMode(id: string): AgentModeDefinition {
  return AGENT_MODES.find((mode) => mode.id === id) ?? AGENT_MODES[0];
}
