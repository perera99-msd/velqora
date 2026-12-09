"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertCircle,
  AlertTriangle,
  Check,
  CheckCircle2,
  Copy,
  Gavel,
  KeyRound,
  Loader2,
  Scale,
  Sparkles,
} from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { KeyMetadata } from "@/lib/api/types";
import { getProviderDisplayName } from "@/lib/providers/config";
import {
  powerAgentsClient,
  type CouncilPanelResponseItem,
  type CouncilQueryResponse,
  type PowerAgentsApiClient,
} from "@/lib/power-agents";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

const ZERO_TRAINING_PROVIDERS = new Set([
  "groq",
  "cloudflare-workers-ai",
  "nvidia-nim",
  "cerebras",
  "sambanova",
  "deepgram",
  "jina-ai",
  "zai",
]);

function normalizePid(pid: string): string {
  return pid.trim().toLowerCase().replace(/_/g, "-");
}

function providerTermsBadgeLabel(providerId: string): string {
  const norm = normalizePid(providerId);
  if (norm === "cohere-trial") {
    return "Non-Commercial Only";
  }
  if (norm === "nvidia-nim") {
    return "Prototyping Only";
  }
  if (ZERO_TRAINING_PROVIDERS.has(norm)) {
    return "Zero-Training";
  }
  return "Provider Free Terms";
}

function PanelResponseCard({ item }: { item: CouncilPanelResponseItem }) {
  const [copied, setCopied] = React.useState(false);

  const handleCopy = async () => {
    if (!item.content) return;
    try {
      await navigator.clipboard.writeText(item.content);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // Clipboard API unavailable in headless runners
    }
  };

  return (
    <Card
      data-testid={`council-panel-card-${item.slot}`}
      className="flex flex-col justify-between"
    >
      <CardHeader className="space-y-2 pb-3">
        <div className="flex flex-wrap items-center justify-between gap-1.5">
          <Badge variant="default">
            Panel {item.slot} • {getProviderDisplayName(item.provider_id)}
          </Badge>
          <Badge
            variant={item.status === "ok" ? "success" : "destructive"}
            data-testid={`council-panel-status-${item.slot}`}
          >
            {item.status === "ok"
              ? `${item.latency_ms} ms`
              : item.status === "timeout"
                ? "Timed Out"
                : "Provider Error"}
          </Badge>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-1.5 text-xs text-zinc-600 dark:text-zinc-400">
          <span className="font-mono">{item.model_id}</span>
          <span>{providerTermsBadgeLabel(item.provider_id)}</span>
        </div>
      </CardHeader>

      <CardContent className="flex flex-1 flex-col justify-between space-y-3">
        {item.status === "ok" && item.content ? (
          <>
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-zinc-800 dark:text-zinc-200">
              {item.content}
            </p>
            <div className="flex justify-end pt-2">
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => void handleCopy()}
                aria-label={`Copy response from ${getProviderDisplayName(item.provider_id)}`}
              >
                {copied ? (
                  <Check className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>{copied ? "Copied" : "Copy"}</span>
              </Button>
            </div>
          </>
        ) : (
          <div
            role="status"
            className="rounded-lg border border-amber-300 bg-amber-50/90 p-3 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100"
          >
            <p className="font-semibold">
              Panelist unavailable ({item.status.toUpperCase()})
            </p>
            <p className="mt-1">
              {item.error_message ??
                "This provider hit a rate limit or timed out. Remaining panelists were still synthesized."}
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export function CouncilStudio({
  client = powerAgentsClient,
  keysClient = apiClient,
  initialKeys,
  initialResult = null,
  skipInitialFetch = false,
}: {
  client?: PowerAgentsApiClient;
  keysClient?: VelqoraApiClient;
  initialKeys?: KeyMetadata[];
  initialResult?: CouncilQueryResponse | null;
  skipInitialFetch?: boolean;
}) {
  const [keys, setKeys] = React.useState<KeyMetadata[]>(initialKeys ?? []);
  const [prompt, setPrompt] = React.useState("");
  const [privacyShield, setPrivacyShield] = React.useState(false);
  const [running, setRunning] = React.useState(false);
  const [statusMessage, setStatusMessage] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [result, setResult] = React.useState<CouncilQueryResponse | null>(
    initialResult
  );

  React.useEffect(() => {
    if (skipInitialFetch) return;
    let active = true;
    keysClient
      .listKeys()
      .then((res) => {
        if (active) setKeys(res.keys);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [keysClient, skipInitialFetch]);

  const distinctEligibleProviders = React.useMemo(() => {
    const activePids = new Set(
      keys
        .filter((k) => k.status === "active")
        .map((k) => normalizePid(k.provider_id))
        .filter((pid) => !privacyShield || ZERO_TRAINING_PROVIDERS.has(pid))
    );
    return Array.from(activePids);
  }, [keys, privacyShield]);

  const hasEnoughProviders = distinctEligibleProviders.length >= 2;

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!prompt.trim()) return;
    setRunning(true);
    setError(null);
    setStatusMessage(
      "Fanning out concurrently across distinct providers and invoking Judge synthesis..."
    );

    try {
      const res = await client.queryCouncil({
        prompt: prompt.trim(),
        privacy_shield: privacyShield,
        panel_size: 3,
      });
      setResult(res);
      setStatusMessage(
        `Council complete: ${res.responses.filter((r) => r.status === "ok").length} of ${res.responses.length} panelists succeeded.`
      );
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Council query failed. Check your connected provider keys."
      );
      setStatusMessage("");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6" data-testid="council-studio">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Scale
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Council / Consensus Agent</CardTitle>
            </div>
            <Badge
              variant={hasEnoughProviders ? "success" : "warning"}
              data-testid="council-provider-count-badge"
            >
              {distinctEligibleProviders.length} Distinct Eligible{" "}
              {distinctEligibleProviders.length === 1 ? "Provider" : "Providers"}
            </Badge>
          </div>
          <CardDescription>
            Fan out one prompt in parallel to up to 3 distinct free AI providers
            (Groq, Google AI Studio, Z.ai, OpenRouter, etc.), then synthesize a
            unified consensus with a 4th Judge call.
          </CardDescription>
        </CardHeader>

        <CardContent className="space-y-4">
          {!hasEnoughProviders ? (
            <div
              data-testid="council-insufficient-providers-banner"
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50/90 px-4 py-3 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100"
            >
              <div className="flex items-start gap-2">
                <KeyRound className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                <div>
                  <p className="font-semibold">
                    At least 2 distinct eligible providers are required for Council
                    Mode
                  </p>
                  <p className="mt-0.5">
                    {privacyShield
                      ? "Privacy Shield is active — connect a second zero-training provider (e.g., Z.ai or Cerebras) or disable Privacy Shield."
                      : "Connect at least 2 distinct free BYOK keys in Key Onboarding to run parallel consensus."}
                  </p>
                </div>
              </div>
              <Button asChild size="sm" variant="outline">
                <Link href="/onboarding">Add Provider Key →</Link>
              </Button>
            </div>
          ) : null}

          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
            <div>
              <label
                htmlFor="council-prompt-input"
                className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
              >
                Council Prompt
              </label>
              <textarea
                id="council-prompt-input"
                rows={3}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Ask an architecture, strategy, or verification question for multi-model consensus..."
                className="mt-1.5 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-400"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                <input
                  type="checkbox"
                  checked={privacyShield}
                  onChange={(e) => setPrivacyShield(e.target.checked)}
                  className="h-4 w-4 rounded border-zinc-400 text-emerald-700 focus:ring-emerald-600"
                />
                <span>Privacy Shield (Zero-Training Providers Only)</span>
              </label>

              <Button
                type="submit"
                disabled={running || !hasEnoughProviders || !prompt.trim()}
                data-testid="run-council-btn"
              >
                {running ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Sparkles className="h-4 w-4" aria-hidden="true" />
                )}
                <span>{running ? "Convening Council..." : "Convene Council"}</span>
              </Button>
            </div>
          </form>

          <p
            role="status"
            aria-live="polite"
            className="text-xs text-zinc-600 dark:text-zinc-300"
          >
            {statusMessage}
          </p>

          {error ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {running ? (
        <div
          data-testid="council-loading-grid"
          aria-live="polite"
          className="grid gap-4 lg:grid-cols-3"
        >
          {[1, 2, 3].map((slot) => (
            <div
              key={slot}
              className="h-48 animate-pulse rounded-xl border border-zinc-200 bg-zinc-100 dark:border-zinc-800 dark:bg-zinc-900"
            />
          ))}
        </div>
      ) : null}

      {result ? (
        <div className="space-y-6" data-testid="council-results">
          {/* 4th Judge Synthesis Card */}
          <Card
            data-testid="council-judge-card"
            className="border-emerald-300 bg-emerald-50/40 dark:border-emerald-800 dark:bg-emerald-950/20"
          >
            <CardHeader className="pb-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <Gavel
                    className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                    aria-hidden="true"
                  />
                  <CardTitle className="text-base">
                    4th Judge Consensus Synthesis
                  </CardTitle>
                </div>
                <Badge variant="success">
                  Judge: {getProviderDisplayName(result.judge.provider_id)} (
                  {result.judge.model_id})
                </Badge>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-zinc-900 dark:text-zinc-100">
                {result.judge.synthesis}
              </p>

              <div className="grid gap-4 md:grid-cols-2">
                {result.judge.consensus_highlights.length > 0 ? (
                  <div className="space-y-1.5">
                    <p className="text-xs font-semibold text-emerald-900 dark:text-emerald-200">
                      Key Agreements
                    </p>
                    <ul className="space-y-1 text-xs text-zinc-800 dark:text-zinc-200">
                      {result.judge.consensus_highlights.map((pt, idx) => (
                        <li key={idx} className="flex items-start gap-1.5">
                          <CheckCircle2
                            className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-700 dark:text-emerald-400"
                            aria-hidden="true"
                          />
                          <span>{pt}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                {result.judge.disagreements.length > 0 ? (
                  <div className="space-y-1.5">
                    <p className="text-xs font-semibold text-amber-900 dark:text-amber-200">
                      Model Disagreements &amp; Nuances
                    </p>
                    <ul className="space-y-1 text-xs text-zinc-800 dark:text-zinc-200">
                      {result.judge.disagreements.map((pt, idx) => (
                        <li key={idx} className="flex items-start gap-1.5">
                          <AlertTriangle
                            className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-700 dark:text-amber-400"
                            aria-hidden="true"
                          />
                          <span>{pt}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </div>
            </CardContent>
          </Card>

          {/* 3 Side-by-Side Panelist Cards (stacked on mobile, 3-col on desktop) */}
          <div
            data-testid="council-panel-grid"
            className="grid gap-4 lg:grid-cols-3"
          >
            {result.responses.map((item) => (
              <PanelResponseCard key={item.slot} item={item} />
            ))}
          </div>
        </div>
      ) : !running ? (
        <Card data-testid="council-empty-state">
          <CardContent className="py-8 text-center text-sm text-zinc-600 dark:text-zinc-300">
            Enter a prompt above to compare up to 3 distinct AI providers side by
            side with automated Judge synthesis.
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
