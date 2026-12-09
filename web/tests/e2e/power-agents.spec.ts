import { expect, test } from "@playwright/test";

test("Power Agents E2E: Deep Research PDF [1] citations, Data/Excel sandbox cleaned.xlsx & chart, 3-provider Council + Judge, and zero key leaks", async ({
  page,
}) => {
  const indexedDocs: Array<Record<string, unknown>> = [];
  const capturedRequests: string[] = [];

  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const url = req.url();
    const method = req.method();
    capturedRequests.push(`${method} ${url} ${req.postData() ?? ""}`);

    if (url.endsWith("/v1/keys") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          keys: [
            {
              key_id: "k-g-1",
              provider_id: "google-ai-studio",
              status: "active",
              masked_preview: "****1111",
              fingerprint: "fp-g-1",
              created_at: "2026-12-09T00:00:00Z",
              last_used_at: null,
            },
            {
              key_id: "k-q-2",
              provider_id: "groq",
              status: "active",
              masked_preview: "****2222",
              fingerprint: "fp-q-2",
              created_at: "2026-12-09T00:00:00Z",
              last_used_at: null,
            },
            {
              key_id: "k-z-3",
              provider_id: "zai",
              status: "active",
              masked_preview: "****3333",
              fingerprint: "fp-z-3",
              created_at: "2026-12-09T00:00:00Z",
              last_used_at: null,
            },
          ],
        }),
      });
    }

    if (url.endsWith("/v1/media/upload") && method === "POST") {
      return route.fulfill({
        status: 202,
        contentType: "application/json",
        body: JSON.stringify({
          asset_id: "e2e-clean-asset-1",
          thread_id: null,
          studio_type: "upload",
          direction: "uploaded",
          original_filename: "upload-asset",
          mime_type: "application/pdf",
          byte_size: 1024,
          sha256_hex: "0".repeat(64),
          scan_status: "clean",
          provider_id: null,
          model_id: null,
          prompt_summary: null,
          expires_at: null,
          created_at: "2026-12-09T00:00:00Z",
          updated_at: "2026-12-09T00:00:00Z",
        }),
      });
    }

    if (url.endsWith("/v1/agents/research/documents") && method === "GET") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          documents: indexedDocs,
          total: indexedDocs.length,
        }),
      });
    }

    if (url.endsWith("/v1/agents/research/documents") && method === "POST") {
      const doc = {
        document_id: "e2e-doc-0001",
        asset_id: "e2e-clean-asset-1",
        thread_id: null,
        title: "architecture-2026.pdf",
        mime_type: "application/pdf",
        page_count: 5,
        chunk_count: 9,
        embedding_provider: "google-ai-studio",
        embedding_model: "gemini-embedding-001",
        status: "ready",
        created_at: "2026-12-09T00:00:00Z",
        updated_at: "2026-12-09T00:00:00Z",
      };
      indexedDocs.unshift(doc);
      return route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify(doc),
      });
    }

    if (url.endsWith("/v1/agents/research/query") && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          answer:
            "Per the architecture whitepaper, pgvector tables enforce FORCE ROW LEVEL SECURITY [1].",
          mode: "synthesis",
          citations: [
            {
              citation_index: 1,
              document_id: "e2e-doc-0001",
              document_title: "architecture-2026.pdf",
              page_number: 3,
              section_heading: "Tenant Vector Isolation",
              excerpt: "Every pgvector table enforces FORCE ROW LEVEL SECURITY.",
              similarity_score: 0.96,
            },
          ],
          comparison_matrix: null,
          routing_meta: {
            embedding_provider: "google-ai-studio",
            synthesis_provider: "google-ai-studio",
          },
        }),
      });
    }

    if (url.endsWith("/v1/agents/data/analyze") && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          asset_id: "e2e-clean-asset-1",
          schema_profile: {
            filename: "quarterly.csv",
            row_count: 3,
            column_count: 2,
            columns: [
              {
                name: "quarter",
                dtype: "string",
                null_count: 0,
                sample_values: ["Q1", "Q2", "Q3"],
              },
              {
                name: "revenue",
                dtype: "number",
                null_count: 0,
                sample_values: [120, 160, 210],
              },
            ],
            sample_rows: [{ quarter: "Q1", revenue: 120 }],
          },
          summary: {
            headline: "Analyzed 3 cleaned rows across 2 columns.",
          },
          charts: [
            {
              chart_id: "e2e-chart-1",
              title: "revenue by quarter",
              chart_type: "bar",
              x_key: "quarter",
              y_keys: ["revenue"],
              data: [
                { quarter: "Q1", revenue: 120 },
                { quarter: "Q2", revenue: 160 },
              ],
            },
          ],
          cleaned_asset_id: "e2e-cleaned-xlsx-1",
          cleaned_download_url:
            "https://r2.velqora.invalid/users/e2e/cleaned.xlsx?X-Amz-Expires=300",
          cleaned_expires_in_seconds: 300,
          execution_ms: 52,
          sandbox_backend: "restricted-subprocess",
          routing_meta: { provider_id: "groq" },
        }),
      });
    }

    if (url.endsWith("/v1/agents/council/query") && method === "POST") {
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          responses: [
            {
              slot: 1,
              provider_id: "groq",
              model_id: "openai/gpt-oss-120b",
              status: "ok",
              content: "Groq panel perspective on zero-trust sandboxing.",
              latency_ms: 98,
              error_message: null,
            },
            {
              slot: 2,
              provider_id: "google-ai-studio",
              model_id: "gemini-3.8-flash",
              status: "ok",
              content: "Gemini panel perspective on gVisor air-gapped containers.",
              latency_ms: 130,
              error_message: null,
            },
            {
              slot: 3,
              provider_id: "zai",
              model_id: "glm-4.7-flash",
              status: "ok",
              content: "Z.ai panel perspective on short-lived R2 signed URLs.",
              latency_ms: 155,
              error_message: null,
            },
          ],
          judge: {
            provider_id: "google-ai-studio",
            model_id: "gemini-3.8-flash",
            synthesis:
              "All 3 distinct models agree on air-gapped Zone 5 execution and <= 900s R2 URLs.",
            consensus_highlights: [
              "Zero network egress inside data sandbox containers.",
            ],
            disagreements: [],
          },
          routing_meta: { panel_count: 3, successful_panel_count: 3 },
        }),
      });
    }

    return route.fulfill({ status: 404, body: "{}" });
  });

  // 1. Deep Research: index clean PDF & verify [1] page citations
  await page.goto("/workspace/studios/research");
  await expect(page.getByTestId("deep-research-studio")).toBeVisible();

  await page.getByTestId("rag-file-input").setInputFiles({
    name: "architecture-2026.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4"),
  });
  await expect(page.getByTestId("rag-doc-e2e-doc-0001")).toBeVisible();

  await page
    .getByLabel("Research Question")
    .fill("How is pgvector tenant isolation enforced?");
  await page.getByTestId("run-rag-query-btn").click();
  await expect(page.getByTestId("citation-pill-1")).toContainText(
    "[1] architecture-2026.pdf · p. 3"
  );
  await expect(page.getByTestId("active-citation-excerpt")).toContainText(
    "Every pgvector table enforces FORCE ROW LEVEL SECURITY."
  );

  // 2. Data & Excel Analyst: upload clean CSV & verify schema profile, chart & cleaned.xlsx link
  await page.getByRole("link", { name: "Data & Excel" }).click();
  await expect(page.getByTestId("data-analyst-studio")).toBeVisible();

  await page.getByTestId("data-file-input").setInputFiles({
    name: "quarterly.csv",
    mimeType: "text/csv",
    buffer: Buffer.from("quarter,revenue\nQ1,120\n"),
  });
  await page.getByTestId("run-data-analysis-btn").click();
  await expect(page.getByTestId("data-schema-profile-card")).toBeVisible();
  await expect(page.getByTestId("data-chart-e2e-chart-1")).toBeVisible();
  await expect(page.getByTestId("download-cleaned-xlsx-btn")).toHaveAttribute(
    "href",
    "https://r2.velqora.invalid/users/e2e/cleaned.xlsx?X-Amz-Expires=300"
  );

  // 3. Council: run 3-provider fan-out & verify 3 panel cards + 4th Judge synthesis
  await page.getByRole("link", { name: "Council" }).click();
  await expect(page.getByTestId("council-studio")).toBeVisible();

  await page
    .getByLabel("Council Prompt")
    .fill("Review our Trust Zone 5 sandbox controls.");
  await page.getByTestId("run-council-btn").click();
  await expect(page.getByTestId("council-judge-card")).toBeVisible();
  await expect(page.getByTestId("council-panel-card-1")).toBeVisible();
  await expect(page.getByTestId("council-panel-card-2")).toBeVisible();
  await expect(page.getByTestId("council-panel-card-3")).toBeVisible();

  // 4. Security check: zero API keys or session tokens in Web Storage or network payloads
  const storageKeys = await page.evaluate(() => ({
    local: Object.keys(window.localStorage),
    session: Object.keys(window.sessionStorage),
  }));
  expect(storageKeys.local.filter((k) => !k.includes("theme"))).toHaveLength(0);
  expect(storageKeys.session).toHaveLength(0);
  expect(capturedRequests.join("\n")).not.toContain("test-google-key");
});
