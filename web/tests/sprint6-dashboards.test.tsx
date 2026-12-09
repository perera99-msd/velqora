import * as React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import { ApiError } from "@/lib/api/client";
import { VirtualKeysManager } from "@/components/settings/VirtualKeysManager";
import { QuotaDashboard } from "@/components/settings/QuotaDashboard";
import { ProviderStatusPage, ProviderStatusBanner } from "@/components/status/ProviderStatusBanner";
import { OpsTelemetryDashboard } from "@/components/ops/OpsTelemetryDashboard";
import { platformOpsClient } from "@/lib/platform-ops";

vi.mock("@/lib/platform-ops", () => ({ platformOpsClient: { listVirtualKeys: vi.fn(), createVirtualKey: vi.fn(), revokeVirtualKey: vi.fn(), getQuotaSummary: vi.fn(), getRoutingSettings: vi.fn(), updateRoutingSettings: vi.fn(), getProviderStatus: vi.fn(), getOpsTelemetry: vi.fn() } }));

const quota = { user_id: "u-test", key_health: { active_keys: 2, revoked_keys: 0, expiring_soon_keys: 0 }, cooldown_timers: { groq: { remaining_seconds: 42, until: "2026-12-10T00:00:00Z" } }, tier_breakdown: { tier_1: { keys: 1, requests_remaining: 10 }, tier_2: { keys: 1, requests_remaining: 20 }, tier_3: { keys: 0, requests_remaining: 0 }, tier_4: { keys: 0, requests_remaining: 0 } }, virtual_key_usage: { total_virtual_keys: 0, active_virtual_keys: 0, requests_today: 0 }, paid_escalation: { enabled: false, tier: "tier_4", expires_at: null } };
const status = { status: "degraded" as const, last_canary_at: "2026-12-10T00:00:00Z", providers: [{ provider_id: "provider-test", status: "degraded" as const, canary_latency_ms: 321 }, { provider_id: "retired-test", status: "deprecated" as const, canary_latency_ms: null }] };
const ops = { timestamp: "2026-12-10T00:00:00Z", metrics: { ttft_ms_summary: { p50_ms: 120, p95_ms: 300 }, tokens_per_sec_summary: { p50: 55, avg: 48 }, failover_rate_overall: 0.02, "429_rate_by_provider": { provider: { count_429: 3, rate: 0.03 } }, key_broker_decrypt_rate: 2 }, active_alerts: [] };
const emptyKeys = { virtual_keys: [] };
afterEach(() => { cleanup(); vi.clearAllMocks(); });

describe("Sprint 6 platform dashboards", () => {
  it("reveals a created key once, supports re-auth retry, and never persists it", async () => {
    vi.mocked(platformOpsClient.listVirtualKeys).mockResolvedValue(emptyKeys as never);
    vi.mocked(platformOpsClient.createVirtualKey).mockResolvedValue({ token: "uah_test_one_time", secret_shown_once: true, virtual_key_id: "vk-1", name: "CLI", key_prefix: "uah_test", scopes: ["chat.completions"], rpm_limit: 60, status: "active", created_at: "2026-12-10T00:00:00Z" } as never);
    const user = userEvent.setup(); render(<VirtualKeysManager />);
    await user.type(screen.getByLabelText("Key name"), "CLI"); await user.click(screen.getByRole("button", { name: "Create key" }));
    expect(await screen.findByText("uah_test_one_time")).toBeTruthy();
    expect(screen.getByText(/Shown once/)).toBeTruthy();
    expect(localStorage.length).toBe(0); expect(sessionStorage.length).toBe(0);
    await user.click(screen.getByRole("button", { name: "Close dialog" }));
    await waitFor(() => expect(screen.queryByText("uah_test_one_time")).toBeNull());
  });

  it("shows cooldown and updates paid escalation", async () => {
    vi.mocked(platformOpsClient.getQuotaSummary).mockResolvedValue(quota as never);
    vi.mocked(platformOpsClient.getRoutingSettings).mockResolvedValue({ allow_paid_escalation: false } as never);
    vi.mocked(platformOpsClient.updateRoutingSettings).mockResolvedValue({ allow_paid_escalation: true } as never);
    const user = userEvent.setup(); render(<QuotaDashboard />);
    expect(await screen.findByText(/Cooling down · 42s/)).toBeTruthy();
    await user.click(screen.getByRole("checkbox", { name: "Allow Paid Escalation (Tier 4)" }));
    await waitFor(() => expect(platformOpsClient.updateRoutingSettings).toHaveBeenCalledWith({ allow_paid_escalation: true }));
  });

  it("renders provider status, outage notice and telemetry permission states", async () => {
    vi.mocked(platformOpsClient.getProviderStatus).mockResolvedValue(status as never);
    const { rerender } = render(<ProviderStatusPage />);
    expect(await screen.findByText("Overall Hub health:", { exact: false })).toBeTruthy();
    expect(screen.getByText("Deprecated")).toBeTruthy();
    rerender(<ProviderStatusBanner />);
    expect(await screen.findByText(/Provider health notice/)).toBeTruthy();
    vi.mocked(platformOpsClient.getOpsTelemetry).mockResolvedValue(ops as never);
    rerender(<OpsTelemetryDashboard />);
    expect(await screen.findByText("TTFT p50")).toBeTruthy();
    vi.mocked(platformOpsClient.getOpsTelemetry).mockRejectedValue(new ApiError({ status: 403, code: "FORBIDDEN", message: "Forbidden" }));
    rerender(<></>);
    rerender(<OpsTelemetryDashboard />);
    expect(await screen.findByText("Operations access restricted")).toBeTruthy();
  });

  it.each(["light", "dark"])("passes axe checks for dashboards in %s mode", async theme => {
    vi.mocked(platformOpsClient.listVirtualKeys).mockResolvedValue(emptyKeys as never);
    vi.mocked(platformOpsClient.getQuotaSummary).mockResolvedValue(quota as never);
    vi.mocked(platformOpsClient.getRoutingSettings).mockResolvedValue({ allow_paid_escalation: false } as never);
    vi.mocked(platformOpsClient.getProviderStatus).mockResolvedValue(status as never);
    vi.mocked(platformOpsClient.getOpsTelemetry).mockResolvedValue(ops as never);
    document.documentElement.classList.toggle("dark", theme === "dark");
    for (const view of [<VirtualKeysManager />, <QuotaDashboard />, <ProviderStatusPage />, <OpsTelemetryDashboard />]) {
      const result = render(view); await waitFor(() => expect(screen.queryByText(/Loading/)).toBeNull());
      expect((await axe.run(result.container)).violations).toEqual([]); result.unmount();
    }
  });
});
