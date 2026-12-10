import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { ApiError } from "@/lib/api/client";
import type { AccountPrivacyClient } from "@/lib/account-privacy";
import {
  clearCookieConsent,
  COOKIE_CONSENT_STORAGE_KEY,
} from "@/lib/cookie-consent";
import { CookieConsentBanner } from "@/components/legal/CookieConsentBanner";
import { PrivacyPolicyContent } from "@/components/legal/PrivacyPolicyContent";
import { TermsOfServiceContent } from "@/components/legal/TermsOfServiceContent";
import { AccountPrivacyPanel } from "@/components/settings/AccountPrivacyPanel";
import { AdminControlsPanel } from "@/components/ops/AdminControlsPanel";

const pushMock = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: pushMock }),
}));

afterEach(() => {
  cleanup();
  clearCookieConsent();
  localStorage.clear();
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

function buildMockPrivacyClient(): AccountPrivacyClient {
  return {
    setReauthHandler: vi.fn(),
    exportAccountData: vi.fn().mockResolvedValue({
      blob: new Blob(["zip-content"], { type: "application/zip" }),
      filename: "velqora-gdpr-export.zip",
    }),
    deleteAccount: vi.fn().mockResolvedValue({
      deleted: true,
      shredded_keys_count: 2,
      purged_r2_objects: 1,
      revoked_sessions: 1,
      audit_event: "crypto_shred_account",
    }),
    getKillSwitch: vi.fn().mockResolvedValue({
      global_decrypt_disabled: false,
      disabled_providers: ["groq"],
      reason: "Initial baseline",
      updated_at: "2026-12-10T00:00:00Z",
    }),
    updateKillSwitch: vi.fn().mockResolvedValue({
      global_decrypt_disabled: true,
      disabled_providers: ["groq", "google-ai-studio"],
      reason: "SEV-1 containment drill",
      updated_at: "2026-12-10T00:01:00Z",
    }),
    suspendUser: vi.fn().mockResolvedValue({
      user_id: "11111111-1111-4111-8111-111111111111",
      is_active: false,
      suspended: true,
      revoked_sessions: 1,
      reason: "Automated abuse",
      updated_at: "2026-12-10T00:02:00Z",
    }),
    unsuspendUser: vi.fn().mockResolvedValue({
      user_id: "11111111-1111-4111-8111-111111111111",
      is_active: true,
      suspended: false,
      revoked_sessions: 0,
      reason: "Appeal resolved",
      updated_at: "2026-12-10T00:03:00Z",
    }),
  } as unknown as AccountPrivacyClient;
}

describe("Sprint 7 Legal Pack, Account Privacy & Admin Console", () => {
  it("renders public Privacy Policy & Terms of Service with required BYOK and GDPR sections", () => {
    const { rerender } = render(<PrivacyPolicyContent />);
    expect(screen.getByRole("heading", { name: "VELQORA Privacy Policy" })).toBeTruthy();
    expect(screen.getByText(/Zero-Trust Write-Only API Key Storage/)).toBeTruthy();
    expect(screen.getByText(/Zero Prompt or Key Training/)).toBeTruthy();
    expect(screen.getByText(/EU\/UK\/EEA vs\. Non-EEA/)).toBeTruthy();
    expect(screen.getByText(/Self-Service GDPR Data Export/)).toBeTruthy();

    rerender(<TermsOfServiceContent />);
    expect(screen.getByRole("heading", { name: "VELQORA Terms of Service (BYOK)" })).toBeTruthy();
    expect(screen.getByText(/Bring-Your-Own-Key \(BYOK\) Responsibility/)).toBeTruthy();
    expect(screen.getByText(/Third-Party Provider Compliance/)).toBeTruthy();
  });

  it("renders CookieConsentBanner with equal-weight buttons, never writes on mount, and persists choice", async () => {
    const user = userEvent.setup();
    const { unmount } = render(<CookieConsentBanner />);

    // Must not touch Web Storage on initial render
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);

    const essentialBtn = screen.getByRole("button", { name: "Essential Only" });
    const acceptAllBtn = screen.getByRole("button", { name: "Accept All" });
    expect(essentialBtn.className).toEqual(acceptAllBtn.className);

    await user.click(essentialBtn);
    await waitFor(() =>
      expect(screen.queryByTestId("cookie-consent-banner")).toBeNull()
    );
    const savedEssential = JSON.parse(
      localStorage.getItem(COOKIE_CONSENT_STORAGE_KEY) || "{}"
    );
    expect(savedEssential.essential).toBe(true);
    expect(savedEssential.analytics).toBe(false);
    unmount();

    clearCookieConsent();
    render(<CookieConsentBanner />);
    await user.click(screen.getByRole("button", { name: "Accept All" }));
    await waitFor(() =>
      expect(screen.queryByTestId("cookie-consent-banner")).toBeNull()
    );
    const savedAll = JSON.parse(
      localStorage.getItem(COOKIE_CONSENT_STORAGE_KEY) || "{}"
    );
    expect(savedAll.essential).toBe(true);
    expect(savedAll.analytics).toBe(true);
  });

  it("supports 1-click GDPR ZIP export and exact DELETE MY ACCOUNT crypto-shred confirmation", async () => {
    const mockClient = buildMockPrivacyClient();
    const onDeleted = vi.fn();
    const createUrlSpy = vi.fn(() => "blob:velqora-export-test");
    const revokeUrlSpy = vi.fn();
    URL.createObjectURL = createUrlSpy;
    URL.revokeObjectURL = revokeUrlSpy;

    const user = userEvent.setup();
    render(<AccountPrivacyPanel client={mockClient} onAccountDeleted={onDeleted} />);

    await user.click(screen.getByRole("button", { name: "Export My Data (ZIP)" }));
    await waitFor(() => expect(mockClient.exportAccountData).toHaveBeenCalledTimes(1));
    expect(
      await screen.findByText(/Your GDPR export \(velqora-gdpr-export\.zip\) is ready/)
    ).toBeTruthy();
    expect(createUrlSpy).toHaveBeenCalledTimes(1);
    expect(revokeUrlSpy).toHaveBeenCalledWith("blob:velqora-export-test");

    await user.click(screen.getByRole("button", { name: "Delete Account & Crypto-Shred" }));
    const confirmInput = await screen.findByLabelText(/Type DELETE MY ACCOUNT to confirm/i);
    const submitBtn = screen.getByRole("button", { name: "Permanently Delete Account" }) as HTMLButtonElement;
    expect(submitBtn.disabled).toBe(true);

    await user.type(confirmInput, "delete");
    expect(submitBtn.disabled).toBe(true);

    await user.clear(confirmInput);
    await user.type(confirmInput, "DELETE MY ACCOUNT");
    expect(submitBtn.disabled).toBe(false);

    await user.click(submitBtn);
    await waitFor(() =>
      expect(mockClient.deleteAccount).toHaveBeenCalledWith("DELETE MY ACCOUNT")
    );
    expect(onDeleted).toHaveBeenCalledTimes(1);
  });

  it("renders Admin Kill Switch & User Suspension controls on 200 and restricted card on 403", async () => {
    const mockClient = buildMockPrivacyClient();
    const user = userEvent.setup();
    const { rerender } = render(<AdminControlsPanel client={mockClient} />);

    expect(
      await screen.findByRole("heading", { name: /Admin Controls & Kill Switch/ })
    ).toBeTruthy();

    await user.click(
      screen.getByRole("checkbox", {
        name: "Disable ALL Key-Broker decrypt operations globally",
      })
    );
    await user.click(screen.getByRole("checkbox", { name: "google-ai-studio" }));
    await user.type(screen.getByLabelText("Kill-switch audit reason"), "SEV-1 containment drill");
    await user.click(screen.getByRole("button", { name: "Save Kill Switch" }));

    await waitFor(() =>
      expect(mockClient.updateKillSwitch).toHaveBeenCalledWith({
        global_decrypt_disabled: true,
        disabled_providers: ["groq", "google-ai-studio"],
        reason: "SEV-1 containment drill",
      })
    );

    await user.type(
      screen.getByLabelText("Target User ID (UUID)"),
      "11111111-1111-4111-8111-111111111111"
    );
    await user.type(screen.getByLabelText("Suspension audit reason"), "Automated abuse");
    await user.click(screen.getByRole("button", { name: "Suspend Account" }));
    await waitFor(() =>
      expect(mockClient.suspendUser).toHaveBeenCalledWith(
        "11111111-1111-4111-8111-111111111111",
        "Automated abuse"
      )
    );

    await user.click(screen.getByRole("button", { name: "Unsuspend Account" }));
    await waitFor(() =>
      expect(mockClient.unsuspendUser).toHaveBeenCalledWith(
        "11111111-1111-4111-8111-111111111111",
        "Automated abuse"
      )
    );

    // Non-admin 403 state
    vi.mocked(mockClient.getKillSwitch).mockRejectedValueOnce(
      new ApiError({ status: 403, code: "FORBIDDEN", message: "Forbidden" })
    );
    rerender(<></>);
    rerender(<AdminControlsPanel client={mockClient} />);
    expect(await screen.findByText("Admin access restricted")).toBeTruthy();
  });

  it.each(["light", "dark"])(
    "passes axe-core WCAG 2.1 AA checks across Sprint 7 views in %s mode",
    async (theme) => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const mockClient = buildMockPrivacyClient();

      const views = [
        <main key="privacy-doc">
          <PrivacyPolicyContent />
        </main>,
        <main key="terms-doc">
          <TermsOfServiceContent />
        </main>,
        <div key="cookie">
          <CookieConsentBanner />
        </div>,
        <main key="account-privacy">
          <AccountPrivacyPanel client={mockClient} />
        </main>,
        <main key="admin">
          <AdminControlsPanel client={mockClient} />
        </main>,
      ];

      for (const view of views) {
        const result = render(view);
        await waitFor(() => expect(screen.queryByText(/Loading/)).toBeNull());
        expect((await axe.run(result.container)).violations).toEqual([]);
        result.unmount();
      }

      // Also verify the destructive Delete Account Radix modal with axe-core on document.body
      const user = userEvent.setup();
      const modalView = render(
        <main>
          <AccountPrivacyPanel client={mockClient} />
        </main>
      );
      await user.click(screen.getByRole("button", { name: "Delete Account & Crypto-Shred" }));
      await screen.findByLabelText(/Type DELETE MY ACCOUNT to confirm/i);
      expect((await axe.run(document.body)).violations).toEqual([]);
      modalView.unmount();
    }
  );
});
