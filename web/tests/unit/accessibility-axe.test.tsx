import React from "react";
import { render } from "@testing-library/react";
import axe from "axe-core";
import { describe, expect, it, vi } from "vitest";
import { VelqoraApiClient } from "@/lib/api/client";
import type { KeyMetadata } from "@/lib/api/types";
import { ThemeProvider, type ThemeMode } from "@/components/theme-provider";
import {
  LoginForm,
  PasswordResetForms,
  SignupForm,
  VerifyEmailForm,
} from "@/features/auth/auth-forms";
import { SecuritySettingsPanel } from "@/features/auth/security-settings";
import { OnboardingWizard } from "@/features/onboarding/onboarding-wizard";
import { WorkspaceGate } from "@/features/onboarding/workspace-gate";

const SAMPLE_KEYS: KeyMetadata[] = [
  {
    key_id: "11111111-1111-1111-1111-111111111111",
    provider_id: "google_ai_studio",
    masked_preview: "...1111",
    fingerprint: "fp11111111111111",
    status: "active",
    created_at: "2026-12-05T00:00:00Z",
  },
  {
    key_id: "22222222-2222-2222-2222-222222222222",
    provider_id: "groq",
    masked_preview: "...2222",
    fingerprint: "fp22222222222222",
    status: "active",
    created_at: "2026-12-05T00:00:00Z",
  },
];

async function assertNoAxeViolations(
  ui: React.ReactElement,
  theme: ThemeMode
): Promise<void> {
  if (theme === "dark") {
    document.documentElement.classList.add("dark");
  } else {
    document.documentElement.classList.remove("dark");
  }

  const { container, unmount } = render(
    <ThemeProvider initialTheme={theme}>
      <main>{ui}</main>
    </ThemeProvider>
  );

  try {
    const results = await axe.run(container, {
      rules: {
        // jsdom does not compute layout/CSS color contrast; run full structural/ARIA/label rules
        "color-contrast": { enabled: false },
      },
    });
    expect(results.violations).toEqual([]);
  } finally {
    unmount();
  }
}

describe.each<ThemeMode>(["light", "dark"])(
  "WCAG 2.1 AA axe accessibility checks (%s theme)",
  (theme) => {
    it("SignupForm has zero axe violations", async () => {
      await assertNoAxeViolations(<SignupForm />, theme);
    });

    it("LoginForm has zero axe violations", async () => {
      await assertNoAxeViolations(<LoginForm />, theme);
    });

    it("VerifyEmailForm has zero axe violations", async () => {
      await assertNoAxeViolations(<VerifyEmailForm />, theme);
    });

    it("PasswordResetForms has zero axe violations", async () => {
      await assertNoAxeViolations(<PasswordResetForms />, theme);
    });

    it("SecuritySettingsPanel has zero axe violations", async () => {
      const client = new VelqoraApiClient("http://api.test");
      vi.spyOn(client, "listSessions").mockResolvedValue({ sessions: [] });
      await assertNoAxeViolations(<SecuritySettingsPanel client={client} />, theme);
    });

    it("OnboardingWizard has zero axe violations", async () => {
      await assertNoAxeViolations(
        <OnboardingWizard skipInitialFetch initialKeys={SAMPLE_KEYS} />,
        theme
      );
    });

    it("WorkspaceGate (locked and unlocked) has zero axe violations", async () => {
      await assertNoAxeViolations(
        <WorkspaceGate skipInitialFetch initialKeys={[]} />,
        theme
      );
      await assertNoAxeViolations(
        <WorkspaceGate skipInitialFetch initialKeys={SAMPLE_KEYS} />,
        theme
      );
    });
  }
);
