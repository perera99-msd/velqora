import { expect, test } from "@playwright/test";

test("Trust Zone 2 cross-origin artifact sandbox: renders HTML/React/Mermaid and blocks cookie, localStorage, parent DOM, and outbound fetch exfiltration", async ({
  page,
  request,
}) => {
  const apiBase =
    process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";
  const pageOrigin = new URL(
    process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3100"
  ).origin;
  const artifactOrigin =
    process.env.NEXT_PUBLIC_ARTIFACT_ORIGIN ?? "http://127.0.0.1:3001";

  // 1. Verify separate artifact origin enforces hardened CSP and blocks main app routes (404)
  const blockedMainRoute = await request.get(`${artifactOrigin}/workspace`);
  expect(blockedMainRoute.status()).toBe(404);

  const viewerResp = await request.get(`${artifactOrigin}/artifact-viewer`);
  expect(viewerResp.status()).toBe(200);
  const viewerCsp = viewerResp.headers()["content-security-policy"] ?? "";
  expect(viewerCsp).toContain("connect-src 'none'");
  expect(viewerCsp).toContain(`frame-ancestors ${pageOrigin}`);
  expect(viewerResp.headers()["referrer-policy"]).toBe("no-referrer");
  expect(viewerResp.headers()["x-content-type-options"]).toBe("nosniff");

  const corsHeaders = {
    "access-control-allow-origin": pageOrigin,
    "access-control-allow-credentials": "true",
    "access-control-allow-methods": "GET,POST,PUT,PATCH,DELETE,OPTIONS",
    "access-control-allow-headers":
      "Content-Type,X-CSRF-Token,X-Reauth-Token,Accept",
  };

  let chatCall = 0;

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
          models: [],
        }),
      });
      return;
    }

    if (path === "/v1/folders" && method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({ folders: [] }),
      });
      return;
    }

    if (path === "/v1/threads" && method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        headers: corsHeaders,
        body: JSON.stringify({ threads: [], total: 0, limit: 50, offset: 0 }),
      });
      return;
    }

    if (path === "/v1/chat/completions" && method === "POST") {
      chatCall += 1;
      const content =
        chatCall === 1
          ? [
              "Here are your Mermaid and React previews:",
              "",
              "```mermaid",
              "flowchart LR",
              "  U[User Browser] --> Z2[Isolated Artifact Origin]",
              "```",
              "",
              "```jsx",
              "export default function Widget() {",
              "  return <div><h2>React Artifact Rendered</h2></div>;",
              "}",
              "```",
            ].join("\n")
          : [
              "Here is the security probe HTML artifact:",
              "",
              "```html",
              '<div id="probe-output">Running probes...</div>',
              "<script>",
              "(async () => {",
              "  const results = {};",
              "  try {",
              "    results.cookie = document.cookie || 'EMPTY';",
              "  } catch (e) {",
              "    results.cookie = 'BLOCKED:' + e.name;",
              "  }",
              "  try {",
              "    window.localStorage.setItem('x', '1');",
              "    results.localStorage = 'ACCESSIBLE';",
              "  } catch (e) {",
              "    results.localStorage = 'BLOCKED:' + e.name;",
              "  }",
              "  try {",
              "    results.parentDom = window.parent.document.title;",
              "  } catch (e) {",
              "    results.parentDom = 'BLOCKED:' + e.name;",
              "  }",
              "  try {",
              `    await fetch('${apiBase}/v1/keys');`,
              "    results.fetch = 'ALLOWED';",
              "  } catch (e) {",
              "    results.fetch = 'BLOCKED:' + e.name;",
              "  }",
              "  document.getElementById('probe-output').textContent = JSON.stringify(results);",
              "})();",
              "</script>",
              "```",
            ].join("\n");

      const sseBody = [
        `event: velqora.meta\ndata: ${JSON.stringify({
          provider_id: "groq",
          model_id: "openai/gpt-oss-120b",
          tier: "tier_1",
          agent_mode: "coding",
          failover_count: 0,
          recovered_midstream: false,
          failover_events: [],
        })}\n\n`,
        `data: ${JSON.stringify({ choices: [{ delta: { content } }] })}\n\n`,
        "data: [DONE]\n\n",
      ].join("");

      await route.fulfill({
        status: 200,
        contentType: "text/event-stream; charset=utf-8",
        headers: { ...corsHeaders, "cache-control": "no-cache" },
        body: sseBody,
      });
      return;
    }

    await route.fulfill({ status: 404, headers: corsHeaders, body: "{}" });
  });

  await page.goto("/workspace");
  await expect(page.getByTestId("workspace-unlocked")).toBeVisible();

  // Seed a non-httpOnly cookie on the main app origin to prove the artifact frame cannot read it
  await page.evaluate(() => {
    document.cookie = "velqora_parent_canary=CANARY_DO_NOT_LEAK; path=/";
  });

  // 2. Switch to Coding Agent -> render Mermaid & React artifacts on the separate origin
  await page.getByRole("tab", { name: /Code & Architecture/i }).click();
  await page.getByLabel("Prompt message").fill("Render mermaid and react widget");
  await page.getByRole("button", { name: "Send prompt" }).click();

  const previewButtons = page.getByTestId("preview-artifact-trigger");
  await expect(previewButtons).toHaveCount(2);

  // Preview Mermaid diagram
  await previewButtons.nth(0).click();
  const iframeLocator = page.getByTestId("artifact-sandbox-iframe");
  await expect(iframeLocator).toBeVisible();
  await expect(iframeLocator).toHaveAttribute(
    "src",
    `${artifactOrigin}/artifact-viewer`
  );
  await expect(iframeLocator).toHaveAttribute("sandbox", "allow-scripts");

  const frame = page.frameLocator('[data-testid="artifact-sandbox-iframe"]');
  await expect(frame.getByTestId("artifact-mermaid-root")).toContainText(
    "Isolated Artifact Origin"
  );

  // Preview React/JSX component
  await previewButtons.nth(1).click();
  await expect(frame.getByText("React Artifact Rendered")).toBeVisible();

  // 3. Execute malicious script payload inside the isolated HTML artifact
  await page.getByLabel("Prompt message").fill("Run security probe artifact");
  await page.getByRole("button", { name: "Send prompt" }).click();
  await expect(previewButtons).toHaveCount(3);

  await previewButtons.nth(2).click();
  const probeEl = frame.locator("#probe-output");
  await expect(probeEl).toContainText('"fetch":"BLOCKED:', { timeout: 10000 });

  const probeJson = JSON.parse((await probeEl.textContent()) ?? "{}") as {
    cookie: string;
    localStorage: string;
    parentDom: string;
    fetch: string;
  };

  // Assert ALL 4 isolation invariants held in real Chromium!
  expect(probeJson.cookie).not.toContain("CANARY_DO_NOT_LEAK");
  expect(
    probeJson.cookie === "EMPTY" || probeJson.cookie.startsWith("BLOCKED:")
  ).toBe(true);
  expect(probeJson.localStorage).toBe("BLOCKED:SecurityError");
  expect(probeJson.parentDom).toBe("BLOCKED:SecurityError");
  expect(probeJson.fetch).toMatch(/^BLOCKED:/);
});
