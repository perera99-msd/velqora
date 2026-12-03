const AGENTS = [
  { id: "general_chat", name: "General Chat & Smart Orchestrator", tags: "text • vision_in" },
  { id: "code_architect", name: "Code & Architecture Agent", tags: "text • coding" },
  { id: "image_studio", name: "Image Studio Agent", tags: "image_gen" },
  { id: "video_studio", name: "Video Studio Agent", tags: "video_gen • storyboard" },
  { id: "data_analyst", name: "Data & Excel Analyst Agent", tags: "text • coding • tool_calling" },
  { id: "deep_research_rag", name: "Deep Research & Document (RAG)", tags: "long_context • embeddings" },
  { id: "voice_audio_studio", name: "Voice & Audio Studio Agent", tags: "stt • tts" },
  { id: "council_consensus", name: "Council / Consensus Agent", tags: "parallel 3-model + Judge" },
] as const;

export default function HomePage() {
  return (
    <main id="main-content" className="mx-auto max-w-5xl px-6 py-16">
      <header className="mb-12">
        <p className="text-xs font-semibold uppercase tracking-widest text-emerald-400">
          Sprint 0 Workspace Scaffold
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight sm:text-4xl">
          VELQORA — One Universe. Infinite Intelligence.
        </h1>
        <p className="mt-3 max-w-2xl text-sm text-neutral-300">
          Zero-Burn BYOK AI Gateway &amp; Multi-Agent Workspace. Five trust zones, write-only
          KMS-enveloped Key Vault, intelligent Auto Mode failover, and 8 specialized studios.
        </p>
      </header>

      <section aria-labelledby="agents-heading">
        <h2 id="agents-heading" className="mb-4 text-lg font-semibold">
          Eight Specialized Agents (Track 3 Implementation Ready)
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {AGENTS.map((agent) => (
            <article
              key={agent.id}
              className="rounded-lg border border-neutral-800 bg-neutral-900/60 p-4"
            >
              <h3 className="text-sm font-semibold">{agent.name}</h3>
              <p className="mt-2 text-xs text-neutral-400">{agent.tags}</p>
            </article>
          ))}
        </div>
      </section>
    </main>
  );
}
