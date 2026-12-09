import { expect, test } from "@playwright/test";

test("Sprint 6 platform key, quota and public status flow keeps secrets ephemeral", async ({ page }) => {
  let needsReauth = true;
  const createdRequests: Array<Record<string, unknown>> = [];
  const keyItems: Array<Record<string, unknown>> = [];
  const seenResponseBodies: Array<{ method: string; body: string }> = [];
  await page.route("**/v1/**", async route => {
    const request = route.request(); const url = new URL(request.url()); const method = request.method();
    if (method === "GET" && url.pathname === "/v1/keys") return route.fulfill({ json: { keys: ["google-ai-studio", "groq"].map((provider_id, i) => ({ key_id: `k-${i}`, provider_id, status: "active", masked_preview: "****1001", fingerprint: "fp-test", created_at: "2026-12-10T00:00:00Z" })) } });
    if (method === "GET" && url.pathname === "/v1/virtual-keys") {
      const body = { virtual_keys: keyItems };
      seenResponseBodies.push({ method, body: JSON.stringify(body) });
      return route.fulfill({ json: body });
    }
    if (method === "POST" && url.pathname === "/v1/virtual-keys") {
      if (needsReauth) { needsReauth = false; const body = { error: { code: "reauth_required", message: "Step-up re-authentication required" } }; seenResponseBodies.push({ method, body: JSON.stringify(body) }); return route.fulfill({ status: 403, json: body }); }
      const body = request.postDataJSON(); createdRequests.push(body); const key = { virtual_key_id: "vk-1", name: body.name, key_prefix: "uah_test", scopes: body.scopes, rpm_limit: body.rpm_limit, status: "active", created_at: "2026-12-10T00:00:00Z", last_used_at: null };
      keyItems.push(key); const responseBody = { ...key, token: "uah_test_ephemeral", secret_shown_once: true }; seenResponseBodies.push({ method, body: JSON.stringify(responseBody) }); return route.fulfill({ status: 201, json: responseBody });
    }
    if (method === "POST" && url.pathname === "/v1/auth/reauth") return route.fulfill({ json: { reauth_token: "reauth_test_token", csrf_token: "csrf_test_token", expires_in: 300 } });
    if (method === "DELETE" && url.pathname.startsWith("/v1/virtual-keys/")) { keyItems.length = 0; const body = { virtual_key_id: "vk-1", status: "revoked", revoked_at: "2026-12-10T00:00:00Z" }; seenResponseBodies.push({ method, body: JSON.stringify(body) }); return route.fulfill({ json: body }); }
    if (method === "GET" && url.pathname === "/v1/quota/summary") return route.fulfill({ json: { user_id: "u-test", key_health: { active_keys: 2, revoked_keys: 0, expiring_soon_keys: 0 }, cooldown_timers: {}, tier_breakdown: { tier_1: { keys: 2, requests_remaining: 100 }, tier_2: { keys: 0, requests_remaining: 0 }, tier_3: { keys: 0, requests_remaining: 0 }, tier_4: { keys: 0, requests_remaining: 0 } }, virtual_key_usage: { total_virtual_keys: keyItems.length, active_virtual_keys: keyItems.length, requests_today: 1 }, paid_escalation: { enabled: false, tier: "tier_4", expires_at: null } } });
    if (url.pathname === "/v1/settings/routing" && method === "GET") return route.fulfill({ json: { allow_paid_escalation: false, privacy_shield: false, updated_at: "2026-12-10T00:00:00Z" } });
    if (url.pathname === "/v1/settings/routing" && method === "PATCH") return route.fulfill({ json: { allow_paid_escalation: request.postDataJSON().allow_paid_escalation, privacy_shield: false, updated_at: "2026-12-10T00:00:00Z" } });
    if (method === "GET" && url.pathname === "/v1/status") return route.fulfill({ json: { status: "degraded", last_canary_at: "2026-12-10T00:00:00Z", providers: [{ provider_id: "provider-test", status: "degraded", canary_latency_ms: 321 }, { provider_id: "provider-retired-test", status: "deprecated", canary_latency_ms: null }] } });
    return route.fulfill({ status: 404, json: { error: { code: "not_found", message: "Not found" } } });
  });
  await page.goto("/workspace/developer-keys");
  await expect(page.getByTestId("workspace-unlocked")).toBeVisible();
  await page.getByLabel("Key name").fill("CLI test key");
  await page.getByLabel("Restrict key to Coding").check();
  await page.getByRole("button", { name: "Create key" }).click();
  await expect(page.getByRole("heading", { name: "Confirm your identity" })).toBeVisible();
  await page.getByLabel("Current password").fill("test-password-value");
  await page.getByRole("button", { name: "Verify & Continue" }).click();
  await expect(page.getByText("uah_test_ephemeral")).toBeVisible();
  expect(createdRequests[0]?.allowed_agent_modes).toEqual(["coding"]);
  await expect(page.getByText("curl", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close dialog" }).click();
  await expect(page.getByText("uah_test_ephemeral")).toHaveCount(0);
  await page.getByRole("button", { name: "Revoke" }).click();
  page.once("dialog", dialog => dialog.accept());
  await page.getByRole("button", { name: "Revoke" }).click();
  await page.goto("/workspace/quota");
  await expect(page.getByRole("checkbox", { name: "Allow Paid Escalation (Tier 4)" })).toBeVisible();
  const paidEscalation = page.getByRole("checkbox", { name: "Allow Paid Escalation (Tier 4)" });
  await paidEscalation.click();
  await expect(paidEscalation).toBeChecked();
  await page.goto("/status");
  await expect(page.getByText("Degraded", { exact: true })).toBeVisible();
  await expect(page.getByText("Deprecated", { exact: true })).toBeVisible();
  expect(await page.locator("body").innerText()).not.toContain("uah_test_ephemeral");
  expect(seenResponseBodies.filter(response => response.method === "POST" && response.body.includes("uah_test_ephemeral"))).toHaveLength(1);
  expect(seenResponseBodies.filter(response => response.method !== "POST").map(response => response.body).join(" ")).not.toContain("uah_test_ephemeral");
  expect(await page.evaluate(() => `${localStorage.length}:${sessionStorage.length}`)).toBe("0:0");
});
