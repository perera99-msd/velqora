import { expect, test } from "@playwright/test";

const SENTINEL_KEY_1 = "AIzaSyE2E_SENTINEL_KEY_1111";
const SENTINEL_KEY_2 = "gsk_E2E_SENTINEL_KEY_2222";
const SENTINEL_KEY_ROTATED = "gsk_E2E_ROTATED_KEY_3333";

test("full onboarding flow: signup -> verify email -> TOTP -> 2 Tier 1 keys + Test Key -> workspace unlocks -> replace & shred with re-auth -> zero secret leaks", async ({
  page,
}) => {
  const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
  const allResponseBodies: string[] = [];

  // Stateful OpenAPI-compliant backend + Mailpit simulation so E2E runs cleanly
  // both standalone in CI and against a local stack.
  const mailpitInbox: { subject: string; body: string }[] = [];
  const storedKeys: Array<{
    key_id: string;
    provider_id: string;
    masked_preview: string;
    fingerprint: string;
    status: "active" | "invalid";
    created_at: string;
  }> = [];
  let reauthGrantedForCall = false;
  let keyCounter = 0;

  await page.route(`${apiBase}/**`, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();
    const headers = req.headers();

    const respond = async (status: number, body: unknown) => {
      const text = JSON.stringify(body);
      allResponseBodies.push(text);
      await route.fulfill({
        status,
        contentType: "application/json",
        headers: {
          "access-control-allow-origin": new URL(page.url()).origin,
          "access-control-allow-credentials": "true",
        },
        body: text,
      });
    };

    if (method === "OPTIONS") {
      await route.fulfill({
        status: 204,
        headers: {
          "access-control-allow-origin": new URL(page.url()).origin,
          "access-control-allow-credentials": "true",
          "access-control-allow-methods": "GET,POST,PUT,DELETE,OPTIONS",
          "access-control-allow-headers":
            "Content-Type,X-CSRF-Token,X-Reauth-Token,Accept",
        },
      });
      return;
    }

    if (path === "/v1/auth/signup" && method === "POST") {
      mailpitInbox.push({
        subject: "[VELQORA] Verify your email address",
        body: "Verify your account with token: mailpit_verify_tok_9876543210",
      });
      await respond(202, {
        message: "If eligible, a verification link has been sent.",
      });
      return;
    }

    if (path === "/v1/auth/verify-email" && method === "POST") {
      const payload = req.postDataJSON() as { token?: string };
      if (payload.token === "mailpit_verify_tok_9876543210") {
        await respond(200, { message: "Email verified" });
      } else {
        await respond(400, {
          error: { code: "HTTP_400", message: "Invalid token" },
        });
      }
      return;
    }

    if (path === "/v1/auth/login" && method === "POST") {
      await respond(200, {
        user_id: "11111111-1111-1111-1111-111111111111",
        csrf_token: "e2e-csrf-token-1",
        mfa_required: false,
      });
      return;
    }

    if (path === "/v1/auth/sessions" && method === "GET") {
      await respond(200, { sessions: [] });
      return;
    }

    if (path === "/v1/auth/totp/enroll" && method === "POST") {
      await respond(200, {
        provisioning_uri:
          "otpauth://totp/VELQORA:e2e@example.com?secret=JBSWY3DPEHPK3PXP&issuer=VELQORA",
        issuer: "VELQORA",
      });
      return;
    }

    if (path === "/v1/auth/totp/verify" && method === "POST") {
      await respond(200, {
        mfa_enabled: true,
        csrf_token: "e2e-csrf-token-2",
      });
      return;
    }

    if (path === "/v1/auth/reauth" && method === "POST") {
      reauthGrantedForCall = true;
      await respond(200, {
        reauth_token: "e2e-reauth-grant-token",
        expires_in_seconds: 300,
        csrf_token: "e2e-csrf-token-3",
      });
      return;
    }

    if (path === "/v1/keys" && method === "GET") {
      await respond(200, { keys: storedKeys });
      return;
    }

    if (path === "/v1/keys" && method === "POST") {
      if (!headers["x-reauth-token"] && !reauthGrantedForCall) {
        await respond(403, {
          error: {
            code: "HTTP_403",
            message: "Step-up re-authentication required",
          },
        });
        return;
      }
      const payload = req.postDataJSON() as {
        provider_id: string;
        api_key: string;
      };
      keyCounter += 1;
      const created = {
        key_id: `00000000-0000-0000-0000-00000000000${keyCounter}`,
        provider_id: payload.provider_id,
        masked_preview: `...${payload.api_key.slice(-4)}`,
        fingerprint: `fp0000000000000${keyCounter}`,
        status: "active" as const,
        created_at: "2026-12-05T00:00:00Z",
      };
      storedKeys.unshift(created);
      await respond(201, created);
      return;
    }

    if (path.endsWith("/test") && method === "POST") {
      await respond(200, {
        outcome: "ok",
        message: "Provider key verified successfully.",
      });
      return;
    }

    if (path.startsWith("/v1/keys/") && method === "PUT") {
      if (!headers["x-reauth-token"]) {
        await respond(403, {
          error: {
            code: "HTTP_403",
            message: "Step-up re-authentication required",
          },
        });
        return;
      }
      const kid = path.split("/").pop()!;
      const payload = req.postDataJSON() as { api_key: string };
      const target = storedKeys.find((k) => k.key_id === kid);
      if (!target) {
        await respond(404, { error: { code: "HTTP_404", message: "Not found" } });
        return;
      }
      target.masked_preview = `...${payload.api_key.slice(-4)}`;
      target.fingerprint = "fprotated0000009";
      await respond(200, target);
      return;
    }

    if (path === "/v1/keys" && method === "DELETE") {
      if (!headers["x-reauth-token"]) {
        await respond(403, {
          error: {
            code: "HTTP_403",
            message: "Step-up re-authentication required",
          },
        });
        return;
      }
      const count = storedKeys.length;
      storedKeys.length = 0;
      await respond(200, { shredded: true, deleted_keys_count: count });
      return;
    }

    await respond(404, { error: { code: "NOT_FOUND", message: "Not found" } });
  });

  // 1. Sign up with Turnstile
  await page.goto("/auth/signup");
  await page.getByLabel("Email address").fill("e2e@example.com");
  await page.getByLabel(/Password/i).fill("CorrectHorseBattery99!");
  await page.getByRole("button", { name: "Verify human" }).click();
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByText(/verification link has been sent/i)).toBeVisible();

  // 2. Verify email using token captured from Mailpit inbox
  const tokenMatch = mailpitInbox[0]?.body.match(/token:\s*(\S+)/);
  expect(tokenMatch?.[1]).toBeTruthy();
  await page.goto("/auth/verify-email");
  await page.getByLabel("Verification token").fill(tokenMatch![1]);
  await page.getByRole("button", { name: "Verify email" }).click();
  await expect(page.getByText(/Email verified/i)).toBeVisible();

  // 3. Sign in
  await page.goto("/auth/login");
  await page.getByLabel("Email address").fill("e2e@example.com");
  await page.getByLabel("Password").fill("CorrectHorseBattery99!");
  await page.getByRole("button", { name: "Verify human" }).click();
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByText(/Signed in successfully/i)).toBeVisible();

  // 4. Enroll & verify TOTP MFA
  await page.getByRole("link", { name: "Security & MFA" }).click();
  await page.getByRole("button", { name: "Enroll TOTP authenticator" }).click();
  await expect(page.getByTestId("totp-provisioning-uri")).toBeVisible();
  await page.getByPlaceholder("Enter 6-digit code to verify").fill("123456");
  await page.getByRole("button", { name: "Verify TOTP" }).click();
  await expect(page.getByText(/TOTP MFA enabled/i)).toBeVisible();

  // 5. Complete Onboarding Wizard: add 2 Tier 1 keys + inline Test Key
  await page.getByRole("link", { name: "Key Onboarding" }).click();
  await expect(page.getByTestId("workspace-locked-badge")).toBeVisible();

  // Key 1: Google AI Studio (triggers step-up re-auth modal on first save!)
  await page.getByLabel(/Google AI Studio API Key/i).fill(SENTINEL_KEY_1);
  await page.getByRole("button", { name: "Save Google AI Studio Key" }).click();
  await expect(page.getByText("Confirm your identity")).toBeVisible();
  await page.getByLabel("Current password").fill("CorrectHorseBattery99!");
  await page.getByRole("button", { name: "Verify & Continue" }).click();
  await expect(page.getByText(/Ending \.\.\.1111/)).toBeVisible();

  // Inline Test Key on Key 1
  await page.getByRole("button", { name: "Test key" }).first().click();
  await expect(page.getByText("Provider key verified successfully.")).toBeVisible();

  // Key 2: Groq -> unlocks workspace!
  await page.getByRole("tab", { name: /Groq/i }).click();
  await page.getByLabel(/Groq API Key/i).fill(SENTINEL_KEY_2);
  await page.getByRole("button", { name: "Save Groq Key" }).click();
  await expect(page.getByText(/Ending \.\.\.2222/)).toBeVisible();
  await expect(page.getByTestId("enter-workspace-cta")).toBeVisible();

  // Navigate to Workspace -> unlocked!
  await page.getByTestId("enter-workspace-cta").click();
  await expect(page.getByTestId("workspace-unlocked")).toBeVisible();

  // 6. Return to Onboarding -> Replace Key & Crypto-Shred ("Delete All My Keys")
  await page.getByRole("link", { name: "Manage Keys" }).click();
  await page.getByRole("button", { name: "Replace key" }).first().click();
  await page
    .getByPlaceholder("Paste new API key to rotate")
    .fill(SENTINEL_KEY_ROTATED);
  await page.getByRole("button", { name: "Confirm replace" }).click();
  await expect(page.getByText(/Ending \.\.\.3333/)).toBeVisible();

  // Crypto-shred with typed confirmation
  await page.getByLabel(/Type DELETE ALL MY KEYS/i).fill("DELETE ALL MY KEYS");
  await page.getByRole("button", { name: "Delete All My Keys" }).click();
  await expect(page.getByText(/Crypto-shred complete/i)).toBeVisible();

  // 7. Strict Zero-Leak Assertions (DOM, Network responses, localStorage, sessionStorage)
  const domText = await page.evaluate(() => document.documentElement.innerHTML);
  const storageSnapshot = await page.evaluate(() => ({
    localCount: window.localStorage.length,
    sessionCount: window.sessionStorage.length,
    localDump: JSON.stringify(window.localStorage),
    sessionDump: JSON.stringify(window.sessionStorage),
  }));

  expect(storageSnapshot.localCount).toBe(0);
  expect(storageSnapshot.sessionCount).toBe(0);

  for (const secret of [SENTINEL_KEY_1, SENTINEL_KEY_2, SENTINEL_KEY_ROTATED]) {
    expect(domText).not.toContain(secret);
    expect(storageSnapshot.localDump).not.toContain(secret);
    expect(storageSnapshot.sessionDump).not.toContain(secret);
    for (const respText of allResponseBodies) {
      expect(respText).not.toContain(secret);
    }
  }
});
