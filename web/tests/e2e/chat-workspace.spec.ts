import { expect, test } from "@playwright/test";

const SENTINEL_KEY_1 = "AIzaSyE2E_SENTINEL_KEY_1111";
const SENTINEL_KEY_2 = "gsk_E2E_SENTINEL_KEY_2222";

test("unlocked chat workspace: Auto Mode streaming, 429 failover notice, zero external provider calls, and zero secret leaks", async ({
  page,
}) => {
  const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
  const pageOrigin = new URL(
    process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3100"
  ).origin;
  const externalHostsAttempted: string[] = [];
  const allResponseBodies: string[] = [];
  let chatAttempt = 0;

  page.on("request", (req) => {
    const reqUrl = new URL(req.url());
    const allowedOrigins = new Set([new URL(apiBase).origin, pageOrigin]);
    if (!allowedOrigins.has(reqUrl.origin)) {
      externalHostsAttempted.push(reqUrl.origin);
    }
  });

  await page.route(`${apiBase}/**`, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();

    if (method === "OPTIONS") {
      await route.fulfill({
        status: 204,
        headers: {
          "access-control-allow-origin": pageOrigin,
          "access-control-allow-credentials": "true",
          "access-control-allow-methods": "GET,POST,PUT,DELETE,OPTIONS",
          "access-control-allow-headers":
            "Content-Type,X-CSRF-Token,X-Reauth-Token,Accept",
        },
      });
      return;
    }

    if (path === "/v1/keys" && method === "GET") {
      const payload = JSON.stringify({
        keys: [
          {
            key_id: "00000000-0000-0000-0000-000000000001",
            provider_id: "google-ai-studio",
            masked_preview: "...1111",
            fingerprint: "fp11111111111111",
            status: "active",
            created_at: "2026-12-05T00:00:00Z",
          },
          {
            key_id: "00000000-0000-0000-0000-000000000002",
            provider_id: "groq",
            masked_preview: "...2222",
            fingerprint: "fp22222222222222",
            status: "active",
            created_at: "2026-12-05T00:00:00Z",
          },
        ],
      });
      allResponseBodies.push(payload);
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: {
          "access-control-allow-origin": pageOrigin,
          "access-control-allow-credentials": "true",
        },
        body: payload,
      });
      return;
    }

    if (path === "/v1/models" && method === "GET") {
      const catalogPayload = JSON.stringify({
        catalog_version: "2026.12.0",
        schema_version: "1.0.0",
        providers: [],
        models: [
          {
            model_id: "gemini-3.8-flash",
            display_name: "Gemini 3.8 Flash (1M)",
            provider_id: "google-ai-studio",
            provider_name: "Google AI Studio (Gemini)",
            tier: "tier_1",
            capabilities: ["text", "coding", "vision_in", "long_context"],
            context_window: 1000000,
            default_enabled: true,
            user_has_key: true,
            user_key_status: "active",
          },
          {
            model_id: "openai/gpt-oss-120b",
            display_name: "GPT-OSS 120B",
            provider_id: "groq",
            provider_name: "Groq (GroqCloud)",
            tier: "tier_1",
            capabilities: ["text", "coding", "tool_calling"],
            context_window: 128000,
            default_enabled: true,
            user_has_key: true,
            user_key_status: "active",
          },
        ],
      });
      allResponseBodies.push(catalogPayload);
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: {
          "access-control-allow-origin": pageOrigin,
          "access-control-allow-credentials": "true",
        },
        body: catalogPayload,
      });
      return;
    }

    if (path === "/v1/chat/completions" && method === "POST") {
      chatAttempt += 1;
      const sseBody =
        chatAttempt === 1
          ? [
              `event: velqora.meta\ndata: ${JSON.stringify({
                provider_id: "google-ai-studio",
                model_id: "gemini-3.8-flash",
                tier: "tier_1",
                agent_mode: "general",
                failover_count: 0,
                recovered_midstream: false,
                failover_events: [],
              })}\n\n`,
              'data: {"choices":[{"delta":{"content":"Hello from "}}]}\n\n',
              'data: {"choices":[{"delta":{"content":"Auto Mode."}}]}\n\n',
              "data: [DONE]\n\n",
            ].join("")
          : [
              `event: velqora.meta\ndata: ${JSON.stringify({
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
              })}\n\n`,
              'data: {"choices":[{"delta":{"content":"Failover response "}}]}\n\n',
              'data: {"choices":[{"delta":{"content":"streamed seamlessly."}}]}\n\n',
              "data: [DONE]\n\n",
            ].join("");

      allResponseBodies.push(sseBody);
      await route.fulfill({
        status: 200,
        contentType: "text/event-stream; charset=utf-8",
        headers: {
          "access-control-allow-origin": pageOrigin,
          "access-control-allow-credentials": "true",
          "cache-control": "no-cache",
        },
        body: sseBody,
      });
      return;
    }

    await route.fulfill({ status: 404, body: "{}" });
  });

  await page.goto("/workspace");
  await expect(page.getByTestId("workspace-unlocked")).toBeVisible();
  await expect(page.getByRole("tab")).toHaveCount(8);

  // Prompt 1: normal Auto Mode SSE stream
  await page.getByLabel("Prompt message").fill("Test Auto Mode stream");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Hello from Auto Mode.")).toBeVisible();
  await expect(page.getByTestId("routing-meta-pill").first()).toContainText(
    "Google AI Studio"
  );

  // Prompt 2: simulated 429 primary failover -> Groq pill & failover notice
  await page.getByLabel("Prompt message").fill("Trigger primary 429 failover");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(
    page.getByText("Failover response streamed seamlessly.")
  ).toBeVisible();
  await expect(page.getByTestId("failover-notice")).toContainText(
    "Switched to Groq after Google AI Studio rate limit"
  );

  // Assert zero direct calls to external AI providers and zero secret leaks in DOM/Storage
  expect(externalHostsAttempted).toEqual([]);

  const domText = await page.evaluate(() => document.documentElement.innerHTML);
  const storageSnapshot = await page.evaluate(() => ({
    localCount: window.localStorage.length,
    sessionCount: window.sessionStorage.length,
    localDump: JSON.stringify(window.localStorage),
    sessionDump: JSON.stringify(window.sessionStorage),
  }));

  expect(storageSnapshot.localCount).toBe(0);
  expect(storageSnapshot.sessionCount).toBe(0);

  for (const secret of [SENTINEL_KEY_1, SENTINEL_KEY_2]) {
    expect(domText).not.toContain(secret);
    expect(storageSnapshot.localDump).not.toContain(secret);
    expect(storageSnapshot.sessionDump).not.toContain(secret);
    for (const bodyText of allResponseBodies) {
      expect(bodyText).not.toContain(secret);
    }
  }
});
