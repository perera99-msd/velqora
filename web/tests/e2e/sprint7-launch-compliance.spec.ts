import { expect, test } from "@playwright/test";

test("Sprint 7 legal pack, cookie consent, GDPR export, and crypto-shred deletion flow", async ({
  page,
}) => {
  let needsExportReauth = true;
  let needsDeleteReauth = true;
  let capturedDeleteBody: Record<string, unknown> | null = null;

  await page.route("**/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const method = request.method();

    if (method === "GET" && url.pathname === "/v1/keys") {
      return route.fulfill({
        json: {
          keys: ["google-ai-studio", "groq"].map((provider_id, idx) => ({
            key_id: `k-${idx}`,
            provider_id,
            status: "active",
            masked_preview: "****0000",
            fingerprint: "fp-test-0000",
            created_at: "2026-12-10T00:00:00Z",
          })),
        },
      });
    }

    if (method === "GET" && url.pathname === "/v1/status") {
      return route.fulfill({
        json: {
          status: "operational",
          last_canary_at: "2026-12-10T00:00:00Z",
          providers: [
            { provider_id: "google-ai-studio", status: "operational", canary_latency_ms: 95 },
          ],
        },
      });
    }

    if (method === "POST" && url.pathname === "/v1/auth/reauth") {
      return route.fulfill({
        json: {
          reauth_token: "reauth_test_0000",
          csrf_token: "csrf_test_0000",
          expires_in: 300,
        },
      });
    }

    if (method === "POST" && url.pathname === "/v1/account/export") {
      if (needsExportReauth) {
        needsExportReauth = false;
        return route.fulfill({
          status: 403,
          json: {
            error: {
              code: "reauth_required",
              message: "Step-up re-authentication required",
            },
          },
        });
      }
      return route.fulfill({
        status: 200,
        headers: {
          "Content-Type": "application/zip",
          "Content-Disposition": 'attachment; filename="velqora-gdpr-export.zip"',
        },
        body: Buffer.from("PK\x05\x06" + "\x00".repeat(18), "binary"),
      });
    }

    if (method === "POST" && url.pathname === "/v1/account/delete") {
      if (needsDeleteReauth) {
        needsDeleteReauth = false;
        return route.fulfill({
          status: 403,
          json: {
            error: {
              code: "reauth_required",
              message: "Step-up re-authentication required",
            },
          },
        });
      }
      capturedDeleteBody = request.postDataJSON() as Record<string, unknown>;
      return route.fulfill({
        status: 200,
        json: {
          deleted: true,
          shredded_keys_count: 2,
          purged_r2_objects: 1,
          revoked_sessions: 1,
          audit_event: "crypto_shred_account",
        },
      });
    }

    return route.fulfill({
      status: 404,
      json: { error: { code: "not_found", message: "Not found" } },
    });
  });

  // 1. Visit home unauthenticated, inspect cookie banner & dismiss with Essential Only
  await page.goto("/");
  const banner = page.getByTestId("cookie-consent-banner");
  await expect(banner).toBeVisible();
  await expect(banner.getByRole("button", { name: "Essential Only" })).toBeVisible();
  await expect(banner.getByRole("button", { name: "Accept All" })).toBeVisible();
  await banner.getByRole("button", { name: "Essential Only" }).click();
  await expect(banner).toHaveCount(0);

  // 2. Navigate to public Privacy Policy and Terms of Service via footer links
  const footer = page.getByRole("contentinfo");
  await footer.getByRole("link", { name: "Privacy Policy" }).click();
  await expect(page.getByRole("heading", { name: "VELQORA Privacy Policy" })).toBeVisible();

  await footer.getByRole("link", { name: "Terms of Service" }).click();
  await expect(
    page.getByRole("heading", { name: "VELQORA Terms of Service (BYOK)" })
  ).toBeVisible();

  // 3. Open unlocked /workspace/privacy and trigger GDPR ZIP export with step-up re-auth
  await page.goto("/workspace/privacy");
  await expect(page.getByTestId("workspace-unlocked")).toBeVisible();
  await page.getByRole("button", { name: "Export My Data (ZIP)" }).click();

  await expect(page.getByRole("heading", { name: "Confirm your identity" })).toBeVisible();
  await page.getByLabel("Current password").fill("test-aaaa-0000");
  await page.getByRole("button", { name: "Verify & Continue" }).click();
  await expect(
    page.getByText(/Your GDPR export \(velqora-gdpr-export\.zip\) is ready/)
  ).toBeVisible();

  // 4. Open Delete Account modal, verify exact phrase gating, execute crypto-shred & redirect
  await page.getByRole("button", { name: "Delete Account & Crypto-Shred" }).click();
  const phraseInput = page.getByLabel(/Type DELETE MY ACCOUNT to confirm/i);
  const permanentBtn = page.getByRole("button", { name: "Permanently Delete Account" });

  await expect(permanentBtn).toBeDisabled();
  await phraseInput.fill("wrong phrase");
  await expect(permanentBtn).toBeDisabled();

  await phraseInput.fill("DELETE MY ACCOUNT");
  await expect(permanentBtn).toBeEnabled();
  await permanentBtn.click();

  // Step-up re-auth prompt triggers on delete when simulated as expired
  await expect(page.getByRole("heading", { name: "Confirm your identity" })).toBeVisible();
  await page.getByLabel("Current password").fill("test-aaaa-0000");
  await page.getByRole("button", { name: "Verify & Continue" }).click();

  await expect(page).toHaveURL(/\/$/);
  expect(capturedDeleteBody).toEqual({ confirm_phrase: "DELETE MY ACCOUNT" });

  // 5. Verify only non-sensitive cookie consent exists in localStorage, zero secrets/tokens
  const storageSnapshot = await page.evaluate(() => ({
    localKeys: Object.keys(window.localStorage),
    localConsent: window.localStorage.getItem("velqora_cookie_consent"),
    sessionLength: window.sessionStorage.length,
    bodyText: document.body.innerText,
  }));
  expect(storageSnapshot.localKeys).toEqual(["velqora_cookie_consent"]);
  const consentJson = JSON.parse(storageSnapshot.localConsent || "{}");
  expect(consentJson.essential).toBe(true);
  expect(consentJson.analytics).toBe(false);
  expect(storageSnapshot.sessionLength).toBe(0);
  expect(storageSnapshot.bodyText).not.toContain("reauth_test_0000");
  expect(storageSnapshot.bodyText).not.toContain("csrf_test_0000");
});
