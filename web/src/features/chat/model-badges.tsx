"use client";

import * as React from "react";
import Link from "next/link";
import { CheckCircle2, Info, Lock, ShieldCheck, X } from "lucide-react";
import type {
  CatalogModelItem,
  ProviderTermBadges,
} from "@/lib/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { AgentModeId } from "./agent-modes";

const REQUIRED_CAPS_BY_MODE: Record<AgentModeId, readonly string[]> = {
  general: ["text"],
  coding: ["text", "coding"],
  deep_research: ["text"],
  data_analyst: ["text", "coding"],
  vision: ["text", "vision_in"],
  image_studio: ["image_gen"],
  voice_studio: ["text"],
  council: ["text"],
};

export interface ModelCompatibilityCheck {
  compatible: boolean;
  missingCapabilities: string[];
  reasonTooltip: string | null;
}

export function evaluateModelCompatibility(
  model: CatalogModelItem,
  agentMode: AgentModeId
): ModelCompatibilityCheck {
  const required = REQUIRED_CAPS_BY_MODE[agentMode] ?? ["text"];
  const caps = new Set(model.capabilities);
  const missing = required.filter((req) => !caps.has(req));
  if (missing.length === 0) {
    return { compatible: true, missingCapabilities: [], reasonTooltip: null };
  }
  return {
    compatible: false,
    missingCapabilities: missing,
    reasonTooltip: `Incompatible with ${agentMode.replace("_", " ")} mode: missing ${missing.join(", ")} capability.`,
  };
}

export function resolveProviderTerms(
  modelOrTerms?: {
    provider_terms?: ProviderTermBadges;
    privacy_and_terms?: Record<string, unknown>;
  } | null
): ProviderTermBadges | null {
  if (!modelOrTerms) {
    return null;
  }
  if (modelOrTerms.provider_terms) {
    return modelOrTerms.provider_terms;
  }
  const raw = modelOrTerms.privacy_and_terms;
  if (!raw) {
    return null;
  }
  const zeroTraining = Boolean(raw.zero_training_eligible);
  const trains = Boolean(raw.trains_on_free_data);
  const commRaw = String(raw.commercial_use ?? "upstream_varies");
  const uiBadge = typeof raw.ui_badge === "string" ? raw.ui_badge : "";

  return {
    training_policy:
      zeroTraining && !trains
        ? "zero_training"
        : trains
          ? "trains_on_free_data"
          : "upstream_varies",
    commercial_ok: commRaw === "commercial_ok" || commRaw === "paid_terms",
    prototyping_only:
      commRaw === "prototyping_only" || commRaw === "non_commercial_only",
    quota_note: uiBadge,
    ui_badge: uiBadge,
  };
}

export function hasQuotaCutoffWarning(terms: ProviderTermBadges): boolean {
  const combined = `${terms.quota_note} ${terms.ui_badge ?? ""}`.toLowerCase();
  return (
    combined.includes("hard stop") ||
    combined.includes("free quota only") ||
    combined.includes("cutoff") ||
    combined.includes("card terms")
  );
}

export function ProviderTermsBadgeBar({
  terms,
  compact = false,
}: {
  terms: ProviderTermBadges | null;
  compact?: boolean;
}) {
  if (!terms) {
    return null;
  }

  const isZeroTraining = terms.training_policy === "zero_training";
  const isTrainsFree = terms.training_policy === "trains_on_free_data";
  const quotaWarning = hasQuotaCutoffWarning(terms);

  return (
    <div
      data-testid="provider-terms-badges"
      className="flex flex-wrap items-center gap-1.5 text-[11px]"
    >
      {isZeroTraining ? (
        <Badge variant="success">Zero-Training</Badge>
      ) : isTrainsFree ? (
        <Badge variant="warning">Training Outside EEA/UK/CH</Badge>
      ) : (
        <Badge variant="default">Upstream Terms Vary</Badge>
      )}

      {terms.prototyping_only ? (
        <Badge variant="warning">Prototyping Only</Badge>
      ) : terms.commercial_ok ? (
        <Badge variant="success">Commercial OK</Badge>
      ) : (
        <Badge variant="default">Non-Commercial</Badge>
      )}

      {quotaWarning && <Badge variant="warning">Quota Cutoff Warning</Badge>}

      {!compact && terms.quota_note && (
        <span className="text-zinc-600 dark:text-zinc-300">
          {terms.quota_note}
        </span>
      )}
    </div>
  );
}

export function ModelCatalogSheet({
  open,
  models,
  selectedModel,
  agentMode,
  onSelectModel,
  onClose,
}: {
  open: boolean;
  models: CatalogModelItem[];
  selectedModel: string;
  agentMode: AgentModeId;
  onSelectModel: (modelId: string) => void;
  onClose: () => void;
}) {
  const grouped = React.useMemo(() => {
    const map = new Map<
      string,
      { providerName: string; items: CatalogModelItem[] }
    >();
    for (const item of models) {
      const group = map.get(item.provider_id) ?? {
        providerName: item.provider_name,
        items: [],
      };
      group.items.push(item);
      map.set(item.provider_id, group);
    }
    return Array.from(map.entries());
  }, [models]);

  if (!open) {
    return null;
  }

  return (
    <div
      role="dialog"
      aria-modal="false"
      aria-label="Manual model picker and provider terms"
      data-testid="model-picker-sheet"
      className="border-b border-zinc-200 bg-zinc-50/95 p-4 dark:border-zinc-800 dark:bg-zinc-950/95"
    >
      <div className="mb-3 flex items-center justify-between gap-2">
        <div>
          <h3 className="text-xs font-semibold text-zinc-950 dark:text-zinc-50">
            Manual Model Picker & Provider Terms
          </h3>
          <p className="text-[11px] text-zinc-600 dark:text-zinc-400">
            Models incompatible with the active agent mode are disabled with
            capability explanations.
          </p>
        </div>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={onClose}
          aria-label="Close model picker"
        >
          <X className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>

      <div className="max-h-72 space-y-3 overflow-y-auto pr-1">
        <button
          type="button"
          onClick={() => {
            onSelectModel("auto");
            onClose();
          }}
          className={
            selectedModel === "auto"
              ? "flex w-full items-center justify-between rounded-lg border border-emerald-600 bg-emerald-50 px-3 py-2 text-left text-xs font-semibold text-zinc-950 dark:border-emerald-500 dark:bg-emerald-950/50 dark:text-zinc-50"
              : "flex w-full items-center justify-between rounded-lg border border-zinc-200 bg-white px-3 py-2 text-left text-xs text-zinc-900 hover:bg-zinc-100 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100 dark:hover:bg-zinc-800"
          }
        >
          <span className="inline-flex items-center gap-1.5">
            <ShieldCheck
              className="h-4 w-4 text-emerald-700 dark:text-emerald-400"
              aria-hidden="true"
            />
            <span>Auto Mode (Recommended — Automatic Failover)</span>
          </span>
          {selectedModel === "auto" && <Badge variant="success">Active</Badge>}
        </button>

        {grouped.map(([providerId, group]) => {
          const sampleTerms = resolveProviderTerms(group.items[0]);
          const firstItem = group.items[0];
          const keyReady =
            firstItem.user_has_key && firstItem.user_key_status === "active";

          return (
            <div
              key={providerId}
              data-testid={`provider-group-${providerId}`}
              className="rounded-lg border border-zinc-200 bg-white p-3 dark:border-zinc-800 dark:bg-zinc-900"
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span
                    className={
                      keyReady
                        ? "h-2 w-2 rounded-full bg-emerald-500"
                        : firstItem.user_key_status === "invalid"
                          ? "h-2 w-2 rounded-full bg-red-500"
                          : "h-2 w-2 rounded-full bg-zinc-400"
                    }
                    aria-hidden="true"
                  />
                  <span className="text-xs font-semibold text-zinc-950 dark:text-zinc-50">
                    {group.providerName}
                  </span>
                  <span className="text-[11px] text-zinc-500 dark:text-zinc-400">
                    {keyReady
                      ? "Healthy"
                      : firstItem.user_key_status === "invalid"
                        ? "Key invalid"
                        : "Key needed"}
                  </span>
                </div>
                {!keyReady && (
                  <Link
                    href="/onboarding"
                    className="text-[11px] font-medium text-emerald-800 underline dark:text-emerald-300"
                  >
                    Connect key
                  </Link>
                )}
              </div>

              <div className="mb-2">
                <ProviderTermsBadgeBar terms={sampleTerms} compact />
              </div>

              <div className="space-y-1.5">
                {group.items.map((item) => {
                  const compat = evaluateModelCompatibility(item, agentMode);
                  const isSelected = selectedModel === item.model_id;

                  return (
                    <div key={item.model_id} className="space-y-0.5">
                      <button
                        type="button"
                        disabled={!compat.compatible}
                        title={compat.reasonTooltip ?? undefined}
                        aria-label={
                          compat.compatible
                            ? `Select ${item.display_name}`
                            : `${item.display_name} (${compat.reasonTooltip})`
                        }
                        data-testid={`picker-model-${item.model_id}`}
                        onClick={() => {
                          onSelectModel(item.model_id);
                          onClose();
                        }}
                        className={
                          !compat.compatible
                            ? "flex w-full cursor-not-allowed items-center justify-between rounded border border-zinc-200/70 bg-zinc-100/70 px-2.5 py-1.5 text-left text-xs text-zinc-400 dark:border-zinc-800 dark:bg-zinc-950/60 dark:text-zinc-500"
                            : isSelected
                              ? "flex w-full items-center justify-between rounded border border-emerald-600 bg-emerald-50 px-2.5 py-1.5 text-left text-xs font-semibold text-zinc-950 dark:border-emerald-500 dark:bg-emerald-950/50 dark:text-zinc-50"
                              : "flex w-full items-center justify-between rounded border border-zinc-200 px-2.5 py-1.5 text-left text-xs text-zinc-900 hover:bg-zinc-50 dark:border-zinc-800 dark:text-zinc-100 dark:hover:bg-zinc-800/80"
                        }
                      >
                        <span className="inline-flex items-center gap-1.5">
                          {!compat.compatible ? (
                            <Lock className="h-3 w-3 shrink-0" aria-hidden="true" />
                          ) : isSelected ? (
                            <CheckCircle2
                              className="h-3.5 w-3.5 shrink-0 text-emerald-700 dark:text-emerald-400"
                              aria-hidden="true"
                            />
                          ) : null}
                          <span>{item.display_name}</span>
                        </span>
                        <span className="text-[10px] text-zinc-500 dark:text-zinc-400">
                          {item.capabilities.join(" • ")}
                        </span>
                      </button>
                      {!compat.compatible && compat.reasonTooltip && (
                        <p className="flex items-center gap-1 px-1 text-[10px] text-amber-800 dark:text-amber-300">
                          <Info className="h-3 w-3 shrink-0" aria-hidden="true" />
                          <span>{compat.reasonTooltip}</span>
                        </p>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
