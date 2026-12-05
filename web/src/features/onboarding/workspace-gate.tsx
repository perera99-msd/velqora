"use client";

import * as React from "react";
import Link from "next/link";
import { Lock, ShieldCheck } from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { KeyMetadata } from "@/lib/api/types";
import { getTier1GateStatus } from "@/lib/providers/config";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { HubPowerMeter } from "./hub-power-meter";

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

export function WorkspaceGate({
  client = apiClient,
  initialKeys,
  skipInitialFetch = false,
}: {
  client?: VelqoraApiClient;
  initialKeys?: KeyMetadata[];
  skipInitialFetch?: boolean;
}) {
  const [keys, setKeys] = React.useState<KeyMetadata[]>(initialKeys ?? []);
  const [loading, setLoading] = React.useState(!skipInitialFetch);
  const [error, setError] = React.useState<string | null>(null);

  const loadKeys = React.useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await client.listKeys();
      setKeys(res.keys);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Sign in to check your Key Vault status."
      );
    } finally {
      setLoading(false);
    }
  }, [client]);

  React.useEffect(() => {
    if (!skipInitialFetch) {
      void loadKeys();
    }
  }, [loadKeys, skipInitialFetch]);

  const gate = getTier1GateStatus(keys);

  if (loading) {
    return (
      <Card>
        <CardContent className="py-8">
          <p role="status" aria-live="polite" className="text-sm text-zinc-600 dark:text-zinc-300">
            Checking workspace key gate...
          </p>
        </CardContent>
      </Card>
    );
  }

  if (error) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Sign in required</CardTitle>
          <CardDescription>{error}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap gap-2">
          <Button asChild>
            <Link href="/auth/login">Sign in</Link>
          </Button>
          <Button variant="outline" onClick={() => void loadKeys()}>
            Retry
          </Button>
        </CardContent>
      </Card>
    );
  }

  if (!gate.isUnlocked) {
    return (
      <div className="space-y-6" data-testid="workspace-gate-locked">
        <Card className="border-amber-300 dark:border-amber-800">
          <CardHeader>
            <div className="flex items-center gap-2">
              <Lock
                className="h-5 w-5 text-amber-700 dark:text-amber-400"
                aria-hidden="true"
              />
              <CardTitle>Workspace Locked — Complete Starter Setup</CardTitle>
            </div>
            <CardDescription>
              Connect at least {gate.requiredTier1Count} of 3 Mandatory Starter
              (Tier 1) keys (Google AI Studio, Groq, OpenRouter :free) to unlock
              all 8 VELQORA studios. You currently have {gate.activeTier1Count}{" "}
              configured.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Button asChild>
              <Link href="/onboarding">Continue Key Onboarding Wizard</Link>
            </Button>
          </CardContent>
        </Card>

        <HubPowerMeter keys={keys} />
      </div>
    );
  }

  return (
    <div className="space-y-6" data-testid="workspace-unlocked">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <ShieldCheck
              className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
              aria-hidden="true"
            />
            <Badge variant="success">Workspace Unlocked</Badge>
          </div>
          <h1 className="mt-2 text-2xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50">
            VELQORA Multi-Agent Workspace
          </h1>
          <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-300">
            {gate.activeTier1Count} Tier 1 starter provider(s) active. Auto Mode
            failover and write-only Key Vault are armed.
          </p>
        </div>
        <Button asChild variant="outline">
          <Link href="/onboarding">Manage Keys</Link>
        </Button>
      </header>

      <section aria-labelledby="unlocked-agents-heading">
        <h2
          id="unlocked-agents-heading"
          className="mb-3 text-lg font-semibold text-zinc-950 dark:text-zinc-50"
        >
          Eight Specialized Studios
        </h2>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {AGENTS.map((agent) => (
            <Card key={agent.id}>
              <CardHeader className="p-4">
                <h3 className="text-sm font-semibold text-zinc-950 dark:text-zinc-50">
                  {agent.name}
                </h3>
                <p className="mt-1 text-xs text-zinc-600 dark:text-zinc-400">
                  {agent.tags}
                </p>
              </CardHeader>
            </Card>
          ))}
        </div>
      </section>

      <HubPowerMeter keys={keys} />
    </div>
  );
}
