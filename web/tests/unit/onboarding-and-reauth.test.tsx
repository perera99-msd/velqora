import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { VelqoraApiClient } from "@/lib/api/client";
import type { KeyMetadata } from "@/lib/api/types";
import {
  FunnelTracker,
  sanitizeFunnelPayload,
  type FunnelEvent,
} from "@/lib/analytics/funnel";
import {
  getTier1GateStatus,
  PROVIDER_CATALOG,
  type ProviderDefinition,
} from "@/lib/providers/config";
import { buildCspHeader } from "@/middleware";
import { ReauthProvider } from "@/components/reauth-provider";
import { HubPowerMeter } from "@/features/onboarding/hub-power-meter";
import { OnboardingWizard } from "@/features/onboarding/onboarding-wizard";
import { WorkspaceGate } from "@/features/onboarding/workspace-gate";

function makeKey(overrides: Partial<KeyMetadata>): KeyMetadata {
  return {
    key_id: overrides.key_id ?? "11111111-1111-1111-1111-111111111111",
    provider_id: overrides.provider_id ?? "groq",
    masked_preview: overrides.masked_preview ?? "...1111",
    fingerprint: overrides.fingerprint ?? "abcdef0123456789",
    status: overrides.status ?? "active",
    created_at: overrides.created_at ?? "2026-12-05T00:00:00Z",
  };
}

describe("Tier 1 2-of-3 Workspace Gate & Hub Power Meter", () => {
  it("enforces at least 2 active Tier 1 keys before unlocking", () => {
    expect(getTier1GateStatus([]).isUnlocked).toBe(false);
    expect(getTier1GateStatus([makeKey({ provider_id: "groq" })]).isUnlocked).toBe(false);

    // 1 Tier 1 + 1 Tier 2 does NOT satisfy the 2-of-3 Tier 1 gate
    const mixed = getTier1GateStatus([
      makeKey({ key_id: "k1", provider_id: "groq" }),
      makeKey({ key_id: "k2", provider_id: "cloudflare_workers_ai" }),
    ]);
    expect(mixed.isUnlocked).toBe(false);
    expect(mixed.remainingCount).toBe(1);

    // 1 active + 1 invalid Tier 1 does NOT unlock
    const withInvalid = getTier1GateStatus([
      makeKey({ key_id: "k1", provider_id: "groq", status: "active" }),
      makeKey({ key_id: "k2", provider_id: "google_ai_studio", status: "invalid" }),
    ]);
    expect(withInvalid.isUnlocked).toBe(false);

    // 2 active Tier 1 keys unlocks the workspace
    const unlocked = getTier1GateStatus([
      makeKey({ key_id: "k1", provider_id: "groq", status: "active" }),
      makeKey({ key_id: "k2", provider_id: "google_ai_studio", status: "active" }),
    ]);
    expect(unlocked.isUnlocked).toBe(true);
    expect(unlocked.remainingCount).toBe(0);
  });

  it("renders Hub Power Meter dynamically from typed provider config", () => {
    const customProviders: ProviderDefinition[] = [
      ...PROVIDER_CATALOG.slice(0, 3),
      {
        id: "custom_tier2_demo",
        name: "Custom Tier 2 Accelerator",
        shortName: "Custom T2",
        tier: 2,
        mandatoryStarter: false,
        termBadge: "Zero Training",
        capabilitiesUnlocked: ["Custom Audio Synthesis"],
        guideSteps: ["Step 1"],
        warnings: [],
        billingCutoffNote: "Hard quota cutoff.",
        docsUrl: "https://example.invalid/keys",
        keyPlaceholder: "cust_...",
        diagramCaption: "Custom -> Keys",
      },
    ];
    render(<HubPowerMeter keys={[]} providers={customProviders} />);
    expect(screen.getByText("Custom Tier 2 Accelerator")).toBeInTheDocument();
    expect(screen.getByText("Custom Audio Synthesis")).toBeInTheDocument();
  });

  it("locks /workspace with <2 Tier 1 keys and unlocks with >=2", () => {
    const { unmount } = render(
      <WorkspaceGate
        skipInitialFetch
        initialKeys={[makeKey({ provider_id: "groq" })]}
      />
    );
    expect(screen.getByTestId("workspace-gate-locked")).toBeInTheDocument();
    unmount();

    render(
      <WorkspaceGate
        skipInitialFetch
        initialKeys={[
          makeKey({ key_id: "k1", provider_id: "groq" }),
          makeKey({ key_id: "k2", provider_id: "openrouter" }),
        ]}
      />
    );
    expect(screen.getByTestId("workspace-unlocked")).toBeInTheDocument();
  });
});

describe("Onboarding Wizard, Write-Only Keys, Test Key & Re-Auth Retry", () => {
  it("surfaces provider warnings, keeps keys write-only (no reveal button), and tests all outcomes", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");
    const events: FunnelEvent[] = [];
    const tracker = new FunnelTracker({
      name: "memory",
      track: (e) => events.push(e),
    });

    const outcomes = [
      { outcome: "ok" as const, message: "Provider key verified successfully." },
      { outcome: "rate_limited" as const, message: "Provider rate limit reached." },
      { outcome: "timeout" as const, message: "Provider verification timed out." },
      { outcome: "provider_error" as const, message: "Provider returned an error." },
      { outcome: "invalid" as const, message: "Provider rejected key as invalid." },
    ];
    let idx = 0;
    vi.spyOn(client, "testKey").mockImplementation(async () => outcomes[idx++]);

    const saved = makeKey({
      key_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
      provider_id: "google_ai_studio",
      masked_preview: "...9876",
      fingerprint: "fp1234567890abcd",
    });

    render(
      <OnboardingWizard
        client={client}
        tracker={tracker}
        skipInitialFetch
        initialKeys={[saved]}
      />
    );

    // Google AI Studio EEA/UK/CH training warning is visible
    expect(
      screen.getByText(/Data-Training Notice \(Outside EEA\/UK\/CH\)/i)
    ).toBeInTheDocument();

    // Switch to OpenRouter and verify free-tier rate limit warning
    await user.click(screen.getByRole("tab", { name: /OpenRouter/i }));
    expect(
      screen.getByText(/OpenRouter :free Rate & Usage Limits/i)
    ).toBeInTheDocument();

    // Write-only invariant: masked preview + fingerprint shown, NO reveal button
    expect(screen.getByText(/Ending \.\.\.9876/)).toBeInTheDocument();
    expect(screen.getByText(/Fingerprint fp1234567890abcd/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /reveal|show|unmask/i })).toBeNull();

    // Exercise all 5 Test Key outcomes
    const testBtn = screen.getByRole("button", { name: /Test key/i });
    for (const expected of outcomes) {
      await user.click(testBtn);
      await waitFor(() => {
        expect(screen.getByText(expected.message)).toBeInTheDocument();
        expect(screen.getAllByText(expected.outcome).length).toBeGreaterThanOrEqual(1);
      });
    }

    // After 'invalid', badge reflects invalid status
    expect(screen.getByTestId(`saved-key-${saved.key_id}`)).toHaveTextContent("invalid");

    // Funnel analytics recorded zero PII/key material
    expect(events.some((e) => e.event === "wizard_step_viewed")).toBe(true);
    expect(JSON.stringify(events)).not.toContain("AIza");
  });

  it("triggers global step-up re-auth modal on 403 and automatically retries once", async () => {
    const user = userEvent.setup();
    const client = new VelqoraApiClient("http://api.test");
    client.setCsrfToken("csrf-valid");

    let storeCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/v1/keys") && init?.method === "POST") {
        storeCalls += 1;
        const headers = (init.headers ?? {}) as Record<string, string>;
        if (!headers["X-Reauth-Token"]) {
          return new Response(
            JSON.stringify({
              error: {
                code: "HTTP_403",
                message: "Step-up re-authentication required",
              },
            }),
            { status: 403, headers: { "content-type": "application/json" } }
          );
        }
        return new Response(
          JSON.stringify(
            makeKey({
              key_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
              provider_id: "google_ai_studio",
              masked_preview: "...4321",
            })
          ),
          { status: 201, headers: { "content-type": "application/json" } }
        );
      }
      if (url.endsWith("/v1/auth/reauth") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            reauth_token: "fresh-reauth-grant",
            expires_in_seconds: 300,
            csrf_token: "csrf-rotated",
          }),
          { status: 200, headers: { "content-type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ keys: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });

    vi.stubGlobal("fetch", fetchMock);

    try {
      render(
        <ReauthProvider client={client}>
          <OnboardingWizard client={client} skipInitialFetch initialKeys={[]} />
        </ReauthProvider>
      );

      const input = screen.getByLabelText(/Google AI Studio API Key/i);
      const rawSecret = "AIzaSyUNIT_TEST_SECRET_4321";
      await user.type(input, rawSecret);
      await user.click(
        screen.getByRole("button", { name: /Save Google AI Studio Key/i })
      );

      // Re-auth modal appears automatically on 403
      await waitFor(() => {
        expect(screen.getByText("Confirm your identity")).toBeInTheDocument();
      });
      expect(screen.getByRole("tab", { name: "Password" })).toBeInTheDocument();
      expect(screen.getByRole("tab", { name: "TOTP Code" })).toBeInTheDocument();
      expect(screen.getByRole("tab", { name: "Passkey" })).toBeInTheDocument();

      await user.type(
        screen.getByLabelText(/Current password/i),
        "CorrectHorseBattery99!"
      );
      await user.click(
        screen.getByRole("button", { name: /Verify & Continue/i })
      );

      // Original storeKey action retried automatically once and succeeded
      await waitFor(() => {
        expect(screen.getByText(/Ending \.\.\.4321/)).toBeInTheDocument();
      });
      expect(storeCalls).toBe(2);

      // Raw key cleared from DOM & input after save
      expect(document.body.textContent).not.toContain(rawSecret);
      expect((input as HTMLInputElement).value).toBe("");
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("Funnel Analytics Sanitization & Nonce CSP", () => {
  it("defaults to noop and strips any non-allowlisted PII/secret fields", () => {
    const tracker = new FunnelTracker();
    expect(tracker.getProviderName()).toBe("noop");

    const sanitized = sanitizeFunnelPayload({
      step: "groq",
      tier: 1,
      provider_id: "groq",
      ...({ email: "pii@example.com", api_key: "gsk_secret" } as Record<string, unknown>),
    });
    expect(Object.keys(sanitized).sort()).toEqual(["provider_id", "step", "tier"]);
  });

  it("generates nonce-based CSP without unsafe-inline scripts and with Turnstile allowlist", () => {
    const csp = buildCspHeader("testnonce123");
    expect(csp).toContain("script-src 'self' 'nonce-testnonce123' 'strict-dynamic' https://challenges.cloudflare.com");
    expect(csp).toContain("style-src 'self' 'nonce-testnonce123'");
    expect(csp).not.toContain("'unsafe-inline'");
    expect(csp).toContain("frame-ancestors 'none'");
  });
});
