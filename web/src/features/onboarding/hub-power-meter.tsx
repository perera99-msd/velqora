"use client";

import * as React from "react";
import { CheckCircle2, Lock, Sparkles, Zap } from "lucide-react";
import type { KeyMetadata } from "@/lib/api/types";
import {
  getTier1GateStatus,
  PROVIDER_CATALOG,
  TIER1_PROVIDERS,
  TIER2_PROVIDERS,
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

export interface HubPowerMeterProps {
  keys: readonly KeyMetadata[];
  providers?: readonly ProviderDefinition[];
  onSelectProvider?: (providerId: string) => void;
}

export function HubPowerMeter({
  keys,
  providers = PROVIDER_CATALOG,
  onSelectProvider,
}: HubPowerMeterProps) {
  const gate = getTier1GateStatus(keys);
  const tier1List = providers.filter((p) => p.tier === 1);
  const tier2List = providers.filter((p) => p.tier === 2);
  const activeSet = new Set(
    keys.filter((k) => k.status === "active").map((k) => k.provider_id)
  );

  return (
    <section aria-labelledby="hub-power-meter-heading" className="space-y-4">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Zap
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle id="hub-power-meter-heading">
                Hub Power Meter
              </CardTitle>
            </div>
            <Badge variant={gate.isUnlocked ? "success" : "warning"}>
              {gate.isUnlocked ? (
                <span className="inline-flex items-center gap-1">
                  <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                  Workspace Unlocked ({gate.powerPercent}% power)
                </span>
              ) : (
                <span className="inline-flex items-center gap-1">
                  <Lock className="h-3.5 w-3.5" aria-hidden="true" />
                  {gate.activeTier1Count}/{gate.requiredTier1Count} Tier 1 Keys
                </span>
              )}
            </Badge>
          </div>
          <CardDescription>
            {gate.isUnlocked
              ? "Your Mandatory Starter (Tier 1) gate is satisfied. Add Tier 2 providers below to unlock Image Studio and deeper failover."
              : `Configure at least ${gate.remainingCount} more Mandatory Starter (Tier 1) key${gate.remainingCount === 1 ? "" : "s"} to unlock the main VELQORA workspace.`}
          </CardDescription>
        </CardHeader>

        <CardContent className="space-y-4">
          {/* Accessible progress bar */}
          <div>
            <div className="mb-1.5 flex items-center justify-between text-xs font-medium text-zinc-700 dark:text-zinc-300">
              <span>Hub Capacity</span>
              <span>{gate.powerPercent}%</span>
            </div>
            <div
              role="progressbar"
              aria-label="Hub Power Meter completion percentage"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={gate.powerPercent}
              className="h-2.5 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800"
            >
              <div
                className="h-full rounded-full bg-emerald-600 transition-all dark:bg-emerald-400"
                style={{ width: `${gate.powerPercent}%` }}
              />
            </div>
          </div>

          {/* Tier 1 summary pills */}
          <div className="grid gap-2 sm:grid-cols-3">
            {(tier1List.length ? tier1List : TIER1_PROVIDERS).map((p) => {
              const configured = activeSet.has(p.id);
              return (
                <div
                  key={p.id}
                  className="flex items-center justify-between rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs dark:border-zinc-800 dark:bg-zinc-950"
                >
                  <span className="font-semibold text-zinc-900 dark:text-zinc-100">
                    {p.shortName}
                  </span>
                  <Badge variant={configured ? "success" : "default"}>
                    {configured ? "Active" : "Needed"}
                  </Badge>
                </div>
              );
            })}
          </div>
        </CardContent>
      </Card>

      {/* Tier 2 encouragement cards */}
      <div>
        <div className="mb-2 flex items-center gap-1.5">
          <Sparkles
            className="h-4 w-4 text-emerald-700 dark:text-emerald-400"
            aria-hidden="true"
          />
          <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
            Boost Your Hub — Optional Tier 2 Providers
          </h3>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          {(tier2List.length ? tier2List : TIER2_PROVIDERS).map((provider) => {
            const configured = activeSet.has(provider.id);
            return (
              <Card key={provider.id} data-testid={`tier2-card-${provider.id}`}>
                <CardHeader className="pb-3">
                  <div className="flex items-center justify-between gap-2">
                    <h4 className="text-sm font-semibold text-zinc-950 dark:text-zinc-50">
                      {provider.name}
                    </h4>
                    <Badge variant={configured ? "success" : "default"}>
                      {configured ? "Connected" : provider.termBadge}
                    </Badge>
                  </div>
                  <CardDescription className="text-xs">
                    {provider.billingCutoffNote}
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  <ul className="flex flex-wrap gap-1.5">
                    {provider.capabilitiesUnlocked.map((cap) => (
                      <li key={cap}>
                        <Badge variant="default">{cap}</Badge>
                      </li>
                    ))}
                  </ul>
                  {onSelectProvider ? (
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() => onSelectProvider(provider.id)}
                    >
                      {configured ? "Manage key" : `Add ${provider.shortName}`}
                    </Button>
                  ) : null}
                </CardContent>
              </Card>
            );
          })}
        </div>
      </div>
    </section>
  );
}
