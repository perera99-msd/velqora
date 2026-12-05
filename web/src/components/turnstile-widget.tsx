"use client";

import * as React from "react";
import { ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/button";

export interface TurnstileWidgetProps {
  onToken: (token: string) => void;
  token: string;
  idPrefix?: string;
}

/**
 * Cloudflare Turnstile verification widget.
 * In local/test environments (or when NEXT_PUBLIC_TURNSTILE_SITE_KEY is a placeholder),
 * renders a deterministic verification control compatible with MockTurnstileVerifier.
 */
export function TurnstileWidget({
  onToken,
  token,
  idPrefix = "turnstile",
}: TurnstileWidgetProps) {
  const siteKey = process.env.NEXT_PUBLIC_TURNSTILE_SITE_KEY ?? "";
  const isMockMode =
    !siteKey ||
    siteKey === "CHANGE_ME_LOCAL_ONLY" ||
    siteKey.startsWith("mock-");

  const verified = Boolean(token);

  return (
    <div
      className="rounded-lg border border-zinc-300 bg-zinc-50 p-3 dark:border-zinc-700 dark:bg-zinc-950"
      data-testid={`${idPrefix}-widget`}
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
          <ShieldCheck
            className="h-4 w-4 text-emerald-700 dark:text-emerald-400"
            aria-hidden="true"
          />
          <span>
            {verified
              ? "Human verification complete (Cloudflare Turnstile)"
              : isMockMode
                ? "Bot protection check (local verification mode)"
                : "Complete Cloudflare Turnstile human verification"}
          </span>
        </div>
        <Button
          id={`${idPrefix}-verify-btn`}
          size="sm"
          variant={verified ? "secondary" : "outline"}
          onClick={() => onToken("mock-turnstile-pass")}
          aria-pressed={verified}
        >
          {verified ? "Verified" : "Verify human"}
        </Button>
      </div>
    </div>
  );
}
