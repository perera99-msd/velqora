"use client";

import * as React from "react";
import Link from "next/link";
import { ArrowRight, KeyRound, Sparkles } from "lucide-react";
import type { IntentDelegationCard } from "@/lib/api/types";
import { getProviderDisplayName } from "@/lib/providers/config";
import { Button } from "@/components/ui/button";
import { AGENT_MODES, type AgentModeId } from "./agent-modes";

const STUDIO_ROUTE_BY_INTENT: Record<string, string> = {
  image_gen: "/workspace/studios/image",
  video_gen: "/workspace/studios/video",
  audio_stt: "/workspace/studios/voice",
  audio_tts: "/workspace/studios/voice",
  data_analysis: "/workspace/studios/data",
  deep_research: "/workspace/studios/research",
  council: "/workspace/studios/council",
};

export function IntentRedirectionCard({
  delegation,
  onSwitchAgent,
}: {
  delegation: IntentDelegationCard;
  onSwitchAgent?: (mode: AgentModeId) => void;
}) {
  const dedicatedStudioRoute = STUDIO_ROUTE_BY_INTENT[delegation.intent];
  const matchingWorkspaceAgent = AGENT_MODES.find(
    (m) => m.id === delegation.target_agent
  );

  if (delegation.has_compatible_key) {
    const label =
      delegation.cta_label ?? `Open in ${delegation.target_studio_label} →`;

    return (
      <div
        data-testid="intent-delegation-card"
        className="mt-2 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-emerald-300 bg-emerald-50/80 px-3.5 py-2.5 text-xs text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/50 dark:text-emerald-100"
      >
        <div className="flex items-start gap-2">
          <Sparkles
            className="mt-0.5 h-4 w-4 shrink-0 text-emerald-700 dark:text-emerald-400"
            aria-hidden="true"
          />
          <div>
            <p className="font-semibold">
              Dedicated Studio Ready: {delegation.target_studio_label}
            </p>
            <p className="text-[11px] text-emerald-900/90 dark:text-emerald-200/90">
              Your connected keys unlock specialized controls in{" "}
              {delegation.target_studio_label}.
            </p>
          </div>
        </div>

        {dedicatedStudioRoute ? (
          <Button asChild size="sm">
            <Link href={dedicatedStudioRoute}>
              <span>{label}</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </Button>
        ) : matchingWorkspaceAgent && onSwitchAgent ? (
          <Button
            type="button"
            size="sm"
            onClick={() => onSwitchAgent(matchingWorkspaceAgent.id)}
          >
            <span>{label}</span>
          </Button>
        ) : (
          <Button asChild size="sm">
            <Link href={delegation.cta_route ?? "/workspace"}>
              <span>{label}</span>
              <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </Button>
        )}
      </div>
    );
  }

  const recProviders = (delegation.recommended_providers ?? []).map((pid) =>
    getProviderDisplayName(pid)
  );

  return (
    <div
      data-testid="intent-missing-key-card"
      className="mt-2 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50/90 px-3.5 py-2.5 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100"
    >
      <div className="flex items-start gap-2">
        <KeyRound
          className="mt-0.5 h-4 w-4 shrink-0 text-amber-700 dark:text-amber-400"
          aria-hidden="true"
        />
        <div>
          <p className="font-semibold">
            Unlock {delegation.target_studio_label} (Free BYOK Key Needed)
          </p>
          <p className="text-[11px] text-amber-900 dark:text-amber-200">
            {recProviders.length > 0
              ? `Recommended free providers: ${recProviders.join(", ")}.`
              : `Connect a compatible provider key to unlock ${delegation.target_studio_label}.`}
          </p>
        </div>
      </div>

      <Button asChild size="sm" variant="outline">
        <Link href={delegation.onboarding_route ?? "/onboarding"}>
          Connect Free Key →
        </Link>
      </Button>
    </div>
  );
}
