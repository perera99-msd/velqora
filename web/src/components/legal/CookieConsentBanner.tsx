"use client";

import * as React from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { readCookieConsent, saveCookieConsent } from "@/lib/cookie-consent";

export function CookieConsentBanner({
  onChoiceSaved,
}: {
  onChoiceSaved?: (analytics: boolean) => void;
}) {
  const [hydrated, setHydrated] = React.useState(false);
  const [visible, setVisible] = React.useState(false);
  const [statusMessage, setStatusMessage] = React.useState("");

  React.useEffect(() => {
    setHydrated(true);
    setVisible(readCookieConsent() === null);
  }, []);

  React.useEffect(() => {
    if (!visible) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setVisible(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [visible]);

  const handleChoose = (analytics: boolean) => {
    saveCookieConsent(analytics);
    setVisible(false);
    setStatusMessage(
      analytics
        ? "Cookie preferences saved: Essential security cookies and optional anonymized analytics enabled."
        : "Cookie preferences saved: Essential security cookies only."
    );
    onChoiceSaved?.(analytics);
  };

  if (!hydrated) {
    return null;
  }

  return (
    <>
      <div role="status" aria-live="polite" className="sr-only">
        {statusMessage}
      </div>
      {visible && (
        <section
          role="region"
          aria-label="Cookie consent"
          data-testid="cookie-consent-banner"
          className="border-t border-zinc-200 bg-zinc-50 px-4 py-4 text-zinc-900 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100 sm:px-6"
        >
          <div className="mx-auto flex max-w-6xl flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
            <div className="space-y-2 text-xs sm:text-sm">
              <p className="font-semibold text-zinc-950 dark:text-zinc-50">
                Cookie &amp; Privacy Preferences
              </p>
              <p className="text-zinc-700 dark:text-zinc-300">
                VELQORA uses strictly necessary security cookies (
                <code className="font-mono text-xs">__Host-velqora_session</code> and{" "}
                <code className="font-mono text-xs">__Host-velqora_csrf</code>) for
                authentication and CSRF protection. Optional anonymized onboarding
                metrics help measure setup reliability with zero PII or API keys.{" "}
                <Link
                  href="/legal/privacy"
                  className="font-semibold text-emerald-700 underline underline-offset-2 hover:text-emerald-800 dark:text-emerald-400 dark:hover:text-emerald-300"
                >
                  Read Privacy Policy
                </Link>
              </p>
              <label className="inline-flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                <input
                  type="checkbox"
                  checked
                  disabled
                  aria-label="Essential security cookies (always active)"
                  className="h-4 w-4 rounded border-zinc-300 accent-emerald-700"
                />
                <span>Essential security cookies (always on — cannot be disabled)</span>
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-3 shrink-0">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => handleChoose(false)}
              >
                Essential Only
              </Button>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => handleChoose(true)}
              >
                Accept All
              </Button>
            </div>
          </div>
        </section>
      )}
    </>
  );
}
