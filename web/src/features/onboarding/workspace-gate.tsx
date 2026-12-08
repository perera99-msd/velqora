"use client";

import * as React from "react";
import Link from "next/link";
import { Lock } from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { KeyMetadata } from "@/lib/api/types";
import { getTier1GateStatus } from "@/lib/providers/config";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { ChatWorkspace } from "@/features/chat/chat-workspace";
import { StudioNavTabs } from "@/components/studios/StudioNavTabs";
import { HubPowerMeter } from "./hub-power-meter";

export function WorkspaceGate({
  client = apiClient,
  initialKeys,
  skipInitialFetch = false,
  children,
}: {
  client?: VelqoraApiClient;
  initialKeys?: KeyMetadata[];
  skipInitialFetch?: boolean;
  children?: React.ReactNode;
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
    <div data-testid="workspace-unlocked">
      <StudioNavTabs />
      {children ?? (
        <ChatWorkspace
          client={client}
          keys={keys}
          skipModelsFetch={skipInitialFetch}
        />
      )}
    </div>
  );
}
