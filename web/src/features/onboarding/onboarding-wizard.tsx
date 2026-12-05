"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ExternalLink,
  KeyRound,
  RefreshCw,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { KeyMetadata, KeyTestOutcome } from "@/lib/api/types";
import {
  funnelTracker,
  type FunnelTracker,
} from "@/lib/analytics/funnel";
import {
  getTier1GateStatus,
  PROVIDER_CATALOG,
  type ProviderDefinition,
} from "@/lib/providers/config";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { HubPowerMeter } from "./hub-power-meter";

type TestUiState =
  | { phase: "idle" }
  | { phase: "testing" }
  | { phase: "done"; outcome: KeyTestOutcome; message: string }
  | { phase: "error"; message: string };

const SHRED_PHRASE = "DELETE ALL MY KEYS";

function countBucket(n: number): "0" | "1" | "2" | "3+" {
  if (n <= 0) return "0";
  if (n === 1) return "1";
  if (n === 2) return "2";
  return "3+";
}

function outcomeBadgeVariant(
  outcome: KeyTestOutcome
): "success" | "destructive" | "warning" {
  if (outcome === "ok") return "success";
  if (outcome === "invalid") return "destructive";
  return "warning";
}

export interface OnboardingWizardProps {
  client?: VelqoraApiClient;
  tracker?: FunnelTracker;
  providers?: readonly ProviderDefinition[];
  initialKeys?: KeyMetadata[];
  skipInitialFetch?: boolean;
}

export function OnboardingWizard({
  client = apiClient,
  tracker = funnelTracker,
  providers = PROVIDER_CATALOG,
  initialKeys,
  skipInitialFetch = false,
}: OnboardingWizardProps) {
  const [keys, setKeys] = React.useState<KeyMetadata[]>(initialKeys ?? []);
  const [loading, setLoading] = React.useState(!skipInitialFetch);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [activeProviderId, setActiveProviderId] = React.useState<string>(
    providers[0]?.id ?? "google_ai_studio"
  );

  // Key creation inputs (per provider, cleared immediately after save)
  const [draftKeys, setDraftKeys] = React.useState<Record<string, string>>({});
  const [savingProvider, setSavingProvider] = React.useState<string | null>(
    null
  );
  const [actionError, setActionError] = React.useState<string | null>(null);
  const [actionStatus, setActionStatus] = React.useState<string | null>(null);

  // Inline test key state per key_id
  const [testStates, setTestStates] = React.useState<
    Record<string, TestUiState>
  >({});

  // Replace key state
  const [replacingKeyId, setReplacingKeyId] = React.useState<string | null>(
    null
  );
  const [replacementDraft, setReplacementDraft] = React.useState("");

  // Crypto-shred state
  const [shredPhrase, setShredPhrase] = React.useState("");
  const [shredding, setShredding] = React.useState(false);

  const unlockedEmittedRef = React.useRef(false);
  const completedAnyStepRef = React.useRef(false);

  const gate = getTier1GateStatus(keys);

  const refreshKeys = React.useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const res = await client.listKeys();
      setKeys(res.keys);
    } catch (err) {
      setLoadError(
        err instanceof ApiError
          ? err.message
          : "Unable to load your Key Vault metadata. Please sign in first."
      );
    } finally {
      setLoading(false);
    }
  }, [client]);

  React.useEffect(() => {
    if (!skipInitialFetch) {
      void refreshKeys();
    }
  }, [refreshKeys, skipInitialFetch]);

  // Privacy-safe funnel analytics: step viewed & abandonment
  React.useEffect(() => {
    const provider = providers.find((p) => p.id === activeProviderId);
    tracker.emit("wizard_step_viewed", {
      step: activeProviderId,
      tier: provider?.tier ?? 1,
      provider_id: activeProviderId,
      count_bucket: countBucket(gate.activeTier1Count),
    });
  }, [activeProviderId, gate.activeTier1Count, providers, tracker]);

  React.useEffect(() => {
    if (gate.isUnlocked && !unlockedEmittedRef.current) {
      unlockedEmittedRef.current = true;
      tracker.emit("wizard_unlocked", {
        step: "workspace_gate",
        tier: 1,
        count_bucket: countBucket(gate.activeTier1Count),
      });
    }
  }, [gate.activeTier1Count, gate.isUnlocked, tracker]);

  React.useEffect(() => {
    return () => {
      if (!unlockedEmittedRef.current && !completedAnyStepRef.current) {
        tracker.emit("wizard_step_abandoned", {
          step: "onboarding_wizard",
          tier: 1,
        });
      }
    };
  }, [tracker]);

  const activeProvider =
    providers.find((p) => p.id === activeProviderId) ?? providers[0];

  const handleSaveKey = async (provider: ProviderDefinition) => {
    const rawKey = (draftKeys[provider.id] ?? "").trim();
    if (rawKey.length < 8) {
      setActionError("Please paste a valid API key (minimum 8 characters).");
      return;
    }
    setSavingProvider(provider.id);
    setActionError(null);
    setActionStatus(null);
    try {
      const created = await client.storeKey({
        provider_id: provider.id,
        api_key: rawKey,
      });
      // Immediately clear plaintext draft from memory & DOM
      setDraftKeys((prev) => ({ ...prev, [provider.id]: "" }));
      setKeys((prev) => [created, ...prev]);
      completedAnyStepRef.current = true;
      setActionStatus(
        `${provider.shortName} key saved (${created.masked_preview}). You can now run Test Key.`
      );
      tracker.emit("wizard_step_completed", {
        step: provider.id,
        tier: provider.tier,
        provider_id: provider.id,
        count_bucket: countBucket(gate.activeTier1Count + (provider.tier === 1 ? 1 : 0)),
      });
    } catch (err) {
      setActionError(
        err instanceof ApiError
          ? err.message
          : "Could not save key. Complete step-up verification and try again."
      );
    } finally {
      setSavingProvider(null);
    }
  };

  const handleTestKey = async (keyRow: KeyMetadata) => {
    setTestStates((prev) => ({
      ...prev,
      [keyRow.key_id]: { phase: "testing" },
    }));
    setActionError(null);
    try {
      const res = await client.testKey(keyRow.key_id);
      setTestStates((prev) => ({
        ...prev,
        [keyRow.key_id]: {
          phase: "done",
          outcome: res.outcome,
          message: res.message,
        },
      }));
      if (res.outcome === "invalid") {
        setKeys((prev) =>
          prev.map((k) =>
            k.key_id === keyRow.key_id ? { ...k, status: "invalid" } : k
          )
        );
      }
      tracker.emit("wizard_step_completed", {
        step: "test_key",
        provider_id: keyRow.provider_id,
        outcome: res.outcome,
      });
    } catch (err) {
      const msg =
        err instanceof ApiError && err.status === 429
          ? `Rate limit reached. Retry in ${err.retryAfter ?? 60} seconds.`
          : err instanceof ApiError
            ? err.message
            : "Key verification failed.";
      setTestStates((prev) => ({
        ...prev,
        [keyRow.key_id]: { phase: "error", message: msg },
      }));
    }
  };

  const handleReplaceKey = async (keyRow: KeyMetadata) => {
    const nextVal = replacementDraft.trim();
    if (nextVal.length < 8) {
      setActionError("Replacement API key must be at least 8 characters.");
      return;
    }
    setActionError(null);
    setActionStatus(null);
    try {
      const updated = await client.replaceKey(keyRow.key_id, {
        api_key: nextVal,
      });
      setReplacementDraft("");
      setReplacingKeyId(null);
      setKeys((prev) =>
        prev.map((k) => (k.key_id === keyRow.key_id ? updated : k))
      );
      setActionStatus(
        `Key replaced cleanly (${updated.masked_preview}). Plaintext cleared.`
      );
    } catch (err) {
      setActionError(
        err instanceof ApiError ? err.message : "Unable to replace key."
      );
    }
  };

  const handleDeleteKey = async (keyRow: KeyMetadata) => {
    setActionError(null);
    setActionStatus(null);
    try {
      await client.deleteKey(keyRow.key_id);
      setKeys((prev) => prev.filter((k) => k.key_id !== keyRow.key_id));
      setActionStatus(`Key ${keyRow.masked_preview} permanently deleted.`);
    } catch (err) {
      setActionError(
        err instanceof ApiError ? err.message : "Unable to delete key."
      );
    }
  };

  const handleShredAll = async (e: React.FormEvent) => {
    e.preventDefault();
    if (shredPhrase.trim() !== SHRED_PHRASE) {
      setActionError(`Type "${SHRED_PHRASE}" exactly to confirm crypto-shred.`);
      return;
    }
    setShredding(true);
    setActionError(null);
    setActionStatus(null);
    try {
      const res = await client.shredAllKeys({
        confirmation: shredPhrase.trim(),
      });
      setKeys([]);
      setShredPhrase("");
      setActionStatus(
        `Crypto-shred complete: ${res.deleted_keys_count} key(s) and your DEK were permanently destroyed.`
      );
    } catch (err) {
      setActionError(
        err instanceof ApiError ? err.message : "Crypto-shred could not complete."
      );
    } finally {
      setShredding(false);
    }
  };

  return (
    <div className="space-y-8">
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-xs font-semibold uppercase tracking-widest text-emerald-700 dark:text-emerald-400">
            Zero-Trust Key Vault Onboarding
          </p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50 sm:text-3xl">
            Connect Your Free AI Provider Keys
          </h1>
          <p className="mt-1.5 max-w-2xl text-sm text-zinc-600 dark:text-zinc-300">
            Keys are envelope-encrypted in our isolated Key Broker and are
            strictly write-only. Configure at least{" "}
            <strong>2 of 3 Mandatory Starter (Tier 1)</strong> providers to
            unlock your workspace.
          </p>
        </div>

        {gate.isUnlocked ? (
          <Button asChild size="lg" data-testid="enter-workspace-cta">
            <Link href="/workspace">
              Enter VELQORA Workspace
              <ArrowRight className="h-4 w-4" aria-hidden="true" />
            </Link>
          </Button>
        ) : (
          <Badge variant="warning" data-testid="workspace-locked-badge">
            Workspace locked — add {gate.remainingCount} more Tier 1 key
            {gate.remainingCount === 1 ? "" : "s"}
          </Badge>
        )}
      </header>

      {/* Hub Power Meter */}
      <HubPowerMeter
        keys={keys}
        providers={providers}
        onSelectProvider={(id) => setActiveProviderId(id)}
      />

      {/* Global status / error live regions */}
      {actionError ? (
        <div
          role="alert"
          aria-live="assertive"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
        >
          {actionError}
        </div>
      ) : null}

      {actionStatus ? (
        <div
          role="status"
          aria-live="polite"
          className="rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
        >
          {actionStatus}
        </div>
      ) : null}

      {/* Provider Wizard Selector Tabs */}
      <section aria-labelledby="provider-wizard-heading" className="space-y-4">
        <h2
          id="provider-wizard-heading"
          className="text-lg font-semibold text-zinc-950 dark:text-zinc-50"
        >
          Step-by-Step Provider Setup Wizard
        </h2>

        <div
          role="tablist"
          aria-label="Choose a provider to configure"
          className="flex flex-wrap gap-2"
        >
          {providers.map((p) => {
            const active = p.id === activeProvider.id;
            const hasKey = keys.some(
              (k) => k.provider_id === p.id && k.status === "active"
            );
            return (
              <Button
                key={p.id}
                role="tab"
                aria-selected={active}
                variant={active ? "primary" : "outline"}
                size="sm"
                onClick={() => setActiveProviderId(p.id)}
              >
                {hasKey ? (
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <KeyRound className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                <span>
                  {p.shortName} (Tier {p.tier})
                </span>
              </Button>
            );
          })}
        </div>

        {/* Active Provider Guide & Write-Only Key Form */}
        {activeProvider ? (
          <Card data-testid={`wizard-panel-${activeProvider.id}`}>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle>{activeProvider.name}</CardTitle>
                  <CardDescription className="mt-1">
                    Tier {activeProvider.tier} •{" "}
                    {activeProvider.mandatoryStarter
                      ? "Mandatory Starter"
                      : "Optional Power Boost"}
                  </CardDescription>
                </div>
                <Badge variant="default">{activeProvider.termBadge}</Badge>
              </div>
            </CardHeader>

            <CardContent className="space-y-5">
              {/* Visual annotated placeholder diagram */}
              <div
                role="img"
                aria-label={activeProvider.diagramCaption}
                className="rounded-lg border border-dashed border-zinc-300 bg-zinc-50 p-4 text-xs text-zinc-700 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-300"
              >
                <p className="font-semibold text-zinc-900 dark:text-zinc-100">
                  Visual Navigation Guide
                </p>
                <p className="mt-1 font-mono">{activeProvider.diagramCaption}</p>
              </div>

              {/* Numbered step-by-step guide */}
              <ol className="list-decimal space-y-2 pl-5 text-sm text-zinc-800 dark:text-zinc-200">
                {activeProvider.guideSteps.map((step, idx) => (
                  <li key={idx}>{step}</li>
                ))}
              </ol>

              <div>
                <a
                  href={activeProvider.docsUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 text-sm font-semibold text-emerald-700 underline hover:text-emerald-800 dark:text-emerald-400 dark:hover:text-emerald-300"
                >
                  Open {activeProvider.shortName} API Key Page
                  <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                </a>
              </div>

              {/* Provider warnings & billing cutoff */}
              {activeProvider.warnings.map((w) => (
                <div
                  key={w.title}
                  className="flex gap-2.5 rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-200"
                >
                  <AlertTriangle
                    className="mt-0.5 h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <div>
                    <p className="font-semibold">{w.title}</p>
                    <p className="mt-0.5">{w.body}</p>
                  </div>
                </div>
              ))}

              <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-xs text-zinc-700 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300">
                <strong className="text-zinc-900 dark:text-zinc-100">
                  Billing &amp; Quota Cutoff:
                </strong>{" "}
                {activeProvider.billingCutoffNote}
              </div>

              {/* Paste-friendly write-only input */}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void handleSaveKey(activeProvider);
                }}
                className="flex flex-col gap-3 sm:flex-row sm:items-end"
              >
                <div className="flex-1">
                  <label
                    htmlFor={`key-input-${activeProvider.id}`}
                    className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
                  >
                    {activeProvider.shortName} API Key (write-only)
                  </label>
                  <Input
                    id={`key-input-${activeProvider.id}`}
                    type="password"
                    autoComplete="off"
                    spellCheck={false}
                    placeholder={activeProvider.keyPlaceholder}
                    value={draftKeys[activeProvider.id] ?? ""}
                    onChange={(e) =>
                      setDraftKeys((prev) => ({
                        ...prev,
                        [activeProvider.id]: e.target.value,
                      }))
                    }
                    className="mt-1.5"
                  />
                </div>
                <Button
                  type="submit"
                  disabled={savingProvider === activeProvider.id}
                >
                  {savingProvider === activeProvider.id
                    ? "Encrypting..."
                    : `Save ${activeProvider.shortName} Key`}
                </Button>
              </form>
            </CardContent>
          </Card>
        ) : null}
      </section>

      {/* Saved Write-Only Keys Section */}
      <section aria-labelledby="saved-keys-heading" className="space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h2
            id="saved-keys-heading"
            className="text-lg font-semibold text-zinc-950 dark:text-zinc-50"
          >
            Your Encrypted Key Vault (Write-Only)
          </h2>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void refreshKeys()}
            disabled={loading}
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            Refresh
          </Button>
        </div>

        {loading ? (
          <Card>
            <CardContent className="py-6">
              <p role="status" aria-live="polite" className="text-sm text-zinc-600 dark:text-zinc-300">
                Loading encrypted key metadata...
              </p>
            </CardContent>
          </Card>
        ) : loadError ? (
          <Card>
            <CardContent className="space-y-3 py-6">
              <p role="alert" aria-live="assertive" className="text-sm text-red-700 dark:text-red-300">
                {loadError}
              </p>
              <Button variant="outline" size="sm" onClick={() => void refreshKeys()}>
                Retry
              </Button>
            </CardContent>
          </Card>
        ) : keys.length === 0 ? (
          <Card>
            <CardContent className="py-6">
              <p className="text-sm text-zinc-600 dark:text-zinc-300">
                No keys stored yet. Paste your first Tier 1 provider key above
                to begin.
              </p>
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-3">
            {keys.map((keyRow) => {
              const tState = testStates[keyRow.key_id] ?? { phase: "idle" };
              const providerMeta = providers.find(
                (p) => p.id === keyRow.provider_id
              );
              return (
                <Card
                  key={keyRow.key_id}
                  data-testid={`saved-key-${keyRow.key_id}`}
                >
                  <CardContent className="space-y-3 pt-5">
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="text-sm font-semibold text-zinc-950 dark:text-zinc-50">
                            {providerMeta?.name ?? keyRow.provider_id}
                          </span>
                          <Badge
                            variant={
                              keyRow.status === "active"
                                ? "success"
                                : "destructive"
                            }
                          >
                            {keyRow.status}
                          </Badge>
                        </div>
                        <p className="mt-1 font-mono text-xs text-zinc-600 dark:text-zinc-400">
                          Ending {keyRow.masked_preview} • Fingerprint{" "}
                          {keyRow.fingerprint}
                        </p>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          size="sm"
                          variant="outline"
                          disabled={tState.phase === "testing"}
                          onClick={() => void handleTestKey(keyRow)}
                        >
                          {tState.phase === "testing"
                            ? "Testing..."
                            : "Test key"}
                        </Button>
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            setReplacingKeyId(
                              replacingKeyId === keyRow.key_id
                                ? null
                                : keyRow.key_id
                            );
                            setReplacementDraft("");
                          }}
                        >
                          Replace key
                        </Button>
                        <Button
                          size="sm"
                          variant="destructive"
                          onClick={() => void handleDeleteKey(keyRow)}
                          aria-label={`Delete key ending ${keyRow.masked_preview}`}
                        >
                          <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                          Delete
                        </Button>
                      </div>
                    </div>

                    {/* Inline Test Key outcome live region */}
                    {tState.phase === "testing" ? (
                      <p
                        role="status"
                        aria-live="polite"
                        className="text-xs text-zinc-600 dark:text-zinc-300"
                      >
                        Testing key connectivity via VELQORA Gateway...
                      </p>
                    ) : tState.phase === "done" ? (
                      <div
                        role="status"
                        aria-live="polite"
                        className="flex flex-wrap items-center gap-2 text-xs"
                      >
                        <Badge variant={outcomeBadgeVariant(tState.outcome)}>
                          {tState.outcome}
                        </Badge>
                        <span className="text-zinc-700 dark:text-zinc-300">
                          {tState.message}
                        </span>
                      </div>
                    ) : tState.phase === "error" ? (
                      <p
                        role="alert"
                        aria-live="assertive"
                        className="text-xs text-red-700 dark:text-red-300"
                      >
                        {tState.message}
                      </p>
                    ) : null}

                    {/* Inline Replace Key form */}
                    {replacingKeyId === keyRow.key_id ? (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          void handleReplaceKey(keyRow);
                        }}
                        className="flex flex-col gap-2 border-t border-zinc-200 pt-3 sm:flex-row dark:border-zinc-800"
                      >
                        <label
                          htmlFor={`replace-input-${keyRow.key_id}`}
                          className="sr-only"
                        >
                          New replacement API key
                        </label>
                        <Input
                          id={`replace-input-${keyRow.key_id}`}
                          type="password"
                          autoComplete="off"
                          required
                          minLength={8}
                          value={replacementDraft}
                          onChange={(e) => setReplacementDraft(e.target.value)}
                          placeholder="Paste new API key to rotate"
                          className="flex-1"
                        />
                        <Button type="submit" size="sm">
                          Confirm replace
                        </Button>
                      </form>
                    ) : null}
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </section>

      {/* Danger Zone: Crypto-Shred ("Delete All My Keys") */}
      <Card className="border-red-300 dark:border-red-900">
        <CardHeader>
          <div className="flex items-center gap-2">
            <ShieldAlert
              className="h-5 w-5 text-red-700 dark:text-red-400"
              aria-hidden="true"
            />
            <CardTitle>Delete All My Keys (Crypto-Shred)</CardTitle>
          </div>
          <CardDescription>
            Permanently destroys your wrapped Data Encryption Key (DEK) and all
            stored API keys. Requires step-up re-authentication and typing{" "}
            <code className="font-mono font-semibold">{SHRED_PHRASE}</code>.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form
            onSubmit={handleShredAll}
            className="flex flex-col gap-3 sm:flex-row sm:items-end"
          >
            <div className="flex-1">
              <label
                htmlFor="shred-confirmation-input"
                className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
              >
                Type {SHRED_PHRASE} to confirm
              </label>
              <Input
                id="shred-confirmation-input"
                type="text"
                autoComplete="off"
                value={shredPhrase}
                onChange={(e) => setShredPhrase(e.target.value)}
                placeholder={SHRED_PHRASE}
                className="mt-1.5"
              />
            </div>
            <Button
              type="submit"
              variant="destructive"
              disabled={shredding || shredPhrase.trim() !== SHRED_PHRASE}
            >
              {shredding ? "Shredding..." : "Delete All My Keys"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
