import { expect, test } from "@playwright/test";

const E2E_SENTINEL_1 = "E2E_SENTINEL_KEY_ALPHA_9999";
const E2E_SENTINEL_2 = "E2E_SENTINEL_KEY_BETA_8888";

test("Sprint 3 Part B E2E: folder & thread creation, branching (< 1 / 2 >), mid-stream interruption recovery, and Coding Agent diff viewer", async ({
  page,
}) => {
  const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
  const pageOrigin = new URL(
    process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3100"
  ).origin;
  const externalHostsAttempted: string[] = [];

  const folders: Array<Record<string, unknown>> = [];
  const threads: Array<Record<string, unknown>> = [];
  let streamCallCount = 0;

  page.on("request", (req) => {
    const reqUrl = new URL(req.url());
    const allowedOrigins = new Set([new URL(apiBase).origin, pageOrigin]);
    if (!allowedOrigins.has(reqUrl.origin)) {
      externalHostsAttempted.push(reqUrl.origin);
    }
  });

  const corsHeaders = {
    "access-control-allow-origin": pageOrigin,
    "access-control-allow-credentials": "true",
    "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
    "access-control-allow-headers":
      "Content-Type,X-CSRF-Token,X-Reauth-Token,Accept",
  };

  await page.route(`${apiBase}/**`, async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    const method = req.method();

    if (method === "OPTIONS") {
      await route.fulfill({ status: 204, headers: corsHeaders });
      return;
    }

    if (path === "/v1/keys" && method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({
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
        }),
      });
      return;
    }

    if (path === "/v1/models" && method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({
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
              capabilities: ["text", "coding", "tool_calling"],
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
        }),
      });
      return;
    }

    if (path === "/v1/folders" && method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({ folders }),
      });
      return;
    }

    if (path === "/v1/folders" && method === "POST") {
      const body = req.postDataJSON() as { name: string; sort_order?: number };
      const created = {
        folder_id: "11111111-2222-3333-4444-555555555555",
        name: body.name,
        sort_order: body.sort_order ?? 0,
        created_at: "2026-12-05T00:00:00Z",
        updated_at: "2026-12-05T00:00:00Z",
      };
      folders.push(created);
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify(created),
      });
      return;
    }

    if (path === "/v1/threads" && method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({
          threads,
          total: threads.length,
          limit: 50,
          offset: 0,
        }),
      });
      return;
    }

    if (path === "/v1/threads" && method === "POST") {
      const body = req.postDataJSON() as {
        title?: string;
        agent_mode?: string;
        folder_id?: string | null;
      };
      const created = {
        thread_id: "66666666-7777-8888-9999-000000000000",
        folder_id: body.folder_id ?? null,
        title: body.title ?? "New Chat",
        agent_mode: body.agent_mode ?? "general",
        pinned: false,
        archived_at: null,
        created_at: "2026-12-05T00:00:00Z",
        updated_at: "2026-12-05T00:00:00Z",
      };
      threads.unshift(created);
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify(created),
      });
      return;
    }

    if (path.endsWith("/branch") && method === "POST") {
      const body = req.postDataJSON() as { content: string; role?: string };
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({
          message_id: "99999999-9999-9999-9999-999999999999",
          thread_id: "66666666-7777-8888-9999-000000000000",
          parent_message_id: null,
          role: body.role ?? "user",
          content: body.content,
          status: "completed",
          provider_id: null,
          model_id: null,
          provider_error_code: null,
          metadata_json: {},
          created_at: "2026-12-05T00:00:05Z",
        }),
      });
      return;
    }

    if (path === "/v1/chat/completions" && method === "POST") {
      streamCallCount += 1;
      let sseBody = "";

      if (streamCallCount === 1) {
        // 1st message: normal completion
        sseBody = [
          `event: velqora.meta\ndata: ${JSON.stringify({
            provider_id: "groq",
            model_id: "openai/gpt-oss-120b",
            tier: "tier_1",
            agent_mode: "general",
            failover_count: 0,
            recovered_midstream: false,
            failover_events: [],
          })}\n\n`,
          'data: {"choices":[{"delta":{"content":"Initial thread reply."}}]}\n\n',
          "data: [DONE]\n\n",
        ].join("");
      } else if (streamCallCount === 2) {
        // 2nd message (after user branch edit): simulated mid-stream interruption!
        sseBody = [
          `event: velqora.meta\ndata: ${JSON.stringify({
            provider_id: "groq",
            model_id: "openai/gpt-oss-120b",
            tier: "tier_1",
            agent_mode: "coding",
            failover_count: 0,
            recovered_midstream: false,
            failover_events: [],
          })}\n\n`,
          'data: {"choices":[{"delta":{"content":"Here is the patch:\\n\\n```diff\\n--- a/server.ts\\n+++ b/server.ts\\n@@ -1 +1 @@\\n-listen(3000)\\n"}}]}\n\n',
          `event: velqora.error\ndata: ${JSON.stringify({
            error: {
              code: "STREAM_INTERRUPTED",
              provider_error_code: "UPSTREAM_ERROR",
              message: "Upstream stream interrupted.",
            },
          })}\n\n`,
          "data: [DONE]\n\n",
        ].join("");
      } else {
        // 3rd message: Continue with Another Model completes the diff!
        sseBody = [
          `event: velqora.meta\ndata: ${JSON.stringify({
            provider_id: "google-ai-studio",
            model_id: "gemini-3.8-flash",
            tier: "tier_1",
            agent_mode: "coding",
            failover_count: 1,
            recovered_midstream: true,
            failover_events: [],
          })}\n\n`,
          'data: {"choices":[{"delta":{"content":"+listen(8080)\\n```"}}]}\n\n',
          "data: [DONE]\n\n",
        ].join("");
      }

      await route.fulfill({
        status: 200,
        contentType: "text/event-stream; charset=utf-8",
        headers: {
          ...corsHeaders,
          "cache-control": "no-cache",
        },
        body: sseBody,
      });
      return;
    }

    await route.fulfill({ status: 404, headers: corsHeaders, body: "{}" });
  });

  await page.goto("/workspace");
  await expect(page.getByTestId("workspace-unlocked")).toBeVisible();

  // 1. Create folder & select it, then click New conversation
  await page.getByRole("button", { name: "New folder" }).click();
  await page.getByPlaceholder("Folder name").fill("Sprint 3 Work");
  await page.getByRole("button", { name: "Save new folder" }).click();
  const folderBtn = page.getByRole("button", {
    name: "Sprint 3 Work",
    exact: true,
  });
  await expect(folderBtn).toBeVisible();

  await folderBtn.click();
  await page.getByTestId("sidebar-new-chat-btn").click();
  await expect(
    page.getByTestId("thread-item-66666666-7777-8888-9999-000000000000")
  ).toBeVisible();

  // 2. Switch to Coding Agent & send initial message
  await page.getByRole("tab", { name: /Code & Architecture/i }).click();
  await page.getByLabel("Prompt message").fill("Draft initial server config");
  await page.getByRole("button", { name: "Send prompt" }).click();
  await expect(page.getByText("Initial thread reply.")).toBeVisible();

  // 3. Edit user message -> creates sibling branch (< 2 / 2 >) which hits mid-stream interruption
  await page.getByRole("button", { name: "Edit message" }).click();
  await page
    .getByLabel("Edit message to create branch")
    .fill("Show unified diff changing port to 8080");
  await page.getByRole("button", { name: "Save & Branch" }).click();

  await expect(page.getByTestId("branch-indicator")).toHaveText("2 / 2");
  const recoveryBanner = page.getByTestId("interrupted-recovery-banner");
  await expect(recoveryBanner).toBeVisible();
  await expect(recoveryBanner).toContainText("UPSTREAM_ERROR");

  // 4. Click "Continue with Another Model" -> completes diff block seamlessly!
  await recoveryBanner
    .getByRole("button", { name: "Continue with Another Model" })
    .click();

  const diffViewer = page.getByTestId("coding-diff-viewer");
  await expect(diffViewer).toBeVisible();
  await expect(diffViewer).toContainText("+listen(8080)");

  // Toggle to Side-by-side diff view
  await diffViewer.getByRole("button", { name: "Side-by-side" }).click();
  await expect(page.getByTestId("diff-split-grid")).toBeVisible();

  // 5. Verify zero external calls and zero secret leaks in DOM or Web Storage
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
  for (const sentinel of [E2E_SENTINEL_1, E2E_SENTINEL_2]) {
    expect(domText).not.toContain(sentinel);
    expect(storageSnapshot.localDump).not.toContain(sentinel);
    expect(storageSnapshot.sessionDump).not.toContain(sentinel);
  }
});
