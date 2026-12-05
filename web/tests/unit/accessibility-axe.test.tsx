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
import { ChatWorkspace } from "@/features/chat/chat-workspace";
import {
  ArtifactPreviewDrawer,
  buildArtifactPayload,
} from "@/components/workspace/ArtifactPreviewDrawer";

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
      iframes: false,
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

    it("ChatWorkspace (empty, streaming, failover pill, and 429 error) has zero axe violations", async () => {
      await assertNoAxeViolations(
        <ChatWorkspace keys={SAMPLE_KEYS} skipModelsFetch />,
        theme
      );

      await assertNoAxeViolations(
        <ChatWorkspace
          keys={SAMPLE_KEYS}
          skipModelsFetch
          initialStreaming
          initialMessages={[
            { id: "m1", role: "user", content: "Explain BYOK routing" },
            {
              id: "m2",
              role: "assistant",
              isStreaming: false,
              content: "Failover succeeded cleanly.\n\n```ts\nexport const ok = true;\n```",
              meta: {
                provider_id: "groq",
                model_id: "openai/gpt-oss-120b",
                tier: "tier_1",
                agent_mode: "general",
                failover_count: 1,
                recovered_midstream: false,
                failover_events: [
                  {
                    from_provider_id: "google-ai-studio",
                    from_model_id: "gemini-3.8-flash",
                    reason: "rate_limited",
                    status_code: 429,
                    retry_after_seconds: 60,
                  },
                ],
              },
            },
          ]}
          initialError={{
            status: 429,
            code: "ALL_PROVIDERS_RATE_LIMITED",
            message: "All eligible provider keys are currently rate-limited.",
            retryAfterSeconds: 30,
          }}
        />,
        theme
      );
    });

    it("Sprint 3 Part B sidebar, model badges, recovery banner, intent cards, and diff viewer have zero axe violations", async () => {
      await assertNoAxeViolations(
        <ChatWorkspace
          keys={SAMPLE_KEYS}
          skipModelsFetch
          initialFolders={[
            {
              folder_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
              name: "Architecture",
              sort_order: 0,
              created_at: "2026-12-05T00:00:00Z",
              updated_at: "2026-12-05T00:00:00Z",
            },
          ]}
          initialThreads={[
            {
              thread_id: "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb",
              folder_id: "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
              title: "Zero-Trust Review",
              agent_mode: "coding",
              pinned: true,
              archived_at: null,
              created_at: "2026-12-05T00:00:00Z",
              updated_at: "2026-12-05T00:00:00Z",
            },
          ]}
          initialCatalog={{
            catalog_version: "2026.12.0",
            schema_version: "1.0.0",
            providers: [],
            models: [
              {
                model_id: "openai/gpt-oss-120b",
                display_name: "GPT-OSS 120B",
                provider_id: "groq",
                provider_name: "Groq (GroqCloud)",
                tier: "tier_1",
                capabilities: ["text", "coding"],
                context_window: 128000,
                default_enabled: true,
                user_has_key: true,
                user_key_status: "active",
                provider_terms: {
                  training_policy: "zero_training",
                  commercial_ok: true,
                  prototyping_only: false,
                  quota_note: "30 RPM / 1K RPD",
                },
              },
            ],
          }}
          initialMessages={[
            {
              id: "u1",
              parentMessageId: null,
              role: "user",
              content: "Original prompt",
            },
            {
              id: "u2",
              parentMessageId: null,
              role: "user",
              content: "Branched prompt",
            },
            {
              id: "a2",
              parentMessageId: "u2",
              role: "assistant",
              status: "interrupted",
              providerErrorCode: "TIMEOUT",
              content:
                "Partial diff:\n\n```diff\n--- a/index.ts\n+++ b/index.ts\n@@ -1 +1 @@\n-oldCall()\n+newCall()\n```",
              meta: {
                provider_id: "groq",
                model_id: "openai/gpt-oss-120b",
                tier: "tier_1",
                agent_mode: "general",
                failover_count: 0,
                recovered_midstream: false,
                failover_events: [],
                provider_terms: {
                  training_policy: "zero_training",
                  commercial_ok: true,
                  prototyping_only: false,
                  quota_note: "30 RPM / 1K RPD",
                },
                delegation: {
                  intent: "image_gen",
                  target_agent: "image_studio",
                  target_studio_label: "Image Studio",
                  has_compatible_key: false,
                  recommended_providers: ["cloudflare-workers-ai"],
                  onboarding_route: "/onboarding",
                },
              },
            },
          ]}
        />,
        theme
      );
    });

    it("ArtifactPreviewDrawer has zero axe violations", async () => {
      await assertNoAxeViolations(
        <ArtifactPreviewDrawer
          artifact={buildArtifactPayload({
            language: "mermaid",
            content: "flowchart TD\n  A[Zone 1] --> B[Zone 2]",
            title: "Trust Boundary Diagram",
          })}
          theme={theme}
          artifactOrigin="http://127.0.0.1:3001"
          onClose={() => {}}
        />,
        theme
      );
    });
  }
);
