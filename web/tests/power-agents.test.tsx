import * as React from "react";
import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import axe from "axe-core";
import type { KeyMetadata } from "@/lib/api/types";
import {
  PowerAgentsApiClient,
  type CouncilQueryResponse,
  type DataAnalyzeResponse,
  type RagDocumentSummary,
} from "@/lib/power-agents";
import { DeepResearchStudio } from "@/components/studios/DeepResearchStudio";
import { DataAnalystStudio } from "@/components/studios/DataAnalystStudio";
import { CouncilStudio } from "@/components/studios/CouncilStudio";

const THREE_ACTIVE_KEYS: KeyMetadata[] = [
  {
    key_id: "k-1",
    provider_id: "google-ai-studio",
    status: "active",
    masked_preview: "****1001",
    fingerprint: "fp-1",
    created_at: "2026-12-09T00:00:00Z",
  },
  {
    key_id: "k-2",
    provider_id: "groq",
    status: "active",
    masked_preview: "****1002",
    fingerprint: "fp-2",
    created_at: "2026-12-09T00:00:00Z",
  },
  {
    key_id: "k-3",
    provider_id: "zai",
    status: "active",
    masked_preview: "****1003",
    fingerprint: "fp-3",
    created_at: "2026-12-09T00:00:00Z",
  },
];

function makeDoc(id: string, title: string): RagDocumentSummary {
  return {
    document_id: id,
    asset_id: `asset-${id}`,
    thread_id: null,
    title,
    mime_type: "application/pdf",
    page_count: 4,
    chunk_count: 8,
    embedding_provider: "google-ai-studio",
    embedding_model: "gemini-embedding-001",
    status: "ready",
    created_at: "2026-12-09T00:00:00Z",
    updated_at: "2026-12-09T00:00:00Z",
  };
}

const SAMPLE_DATA_RESULT: DataAnalyzeResponse = {
  asset_id: "csv-asset-1",
  schema_profile: {
    filename: "revenue.csv",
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
        sample_values: [1200, 1650, 2100],
      },
    ],
    sample_rows: [{ quarter: "Q1", revenue: 1200 }],
  },
  summary: {
    headline: "Analyzed 3 cleaned rows across 2 columns.",
    row_count: 3,
    cleaned_rows: 3,
  },
  charts: [
    {
      chart_id: "chart-1",
      title: "revenue by quarter",
      chart_type: "bar",
      x_key: "quarter",
      y_keys: ["revenue"],
      data: [
        { quarter: "Q1", revenue: 1200 },
        { quarter: "Q2", revenue: 1650 },
      ],
    },
  ],
  cleaned_asset_id: "cleaned-xlsx-1",
  cleaned_download_url:
    "https://r2.velqora.invalid/users/u1/cleaned.xlsx?X-Amz-Expires=300",
  cleaned_expires_in_seconds: 300,
  execution_ms: 48,
  sandbox_backend: "restricted-subprocess",
  routing_meta: { provider_id: "groq" },
};

const SAMPLE_COUNCIL_RESULT: CouncilQueryResponse = {
  responses: [
    {
      slot: 1,
      provider_id: "groq",
      model_id: "openai/gpt-oss-120b",
      status: "ok",
      content: "Groq recommends two-layer RLS + parameterized predicates.",
      latency_ms: 112,
      error_message: null,
    },
    {
      slot: 2,
      provider_id: "google-ai-studio",
      model_id: "gemini-3.8-flash",
      status: "ok",
      content: "Gemini recommends FORCE ROW LEVEL SECURITY on pgvector tables.",
      latency_ms: 145,
      error_message: null,
    },
    {
      slot: 3,
      provider_id: "zai",
      model_id: "glm-4.7-flash",
      status: "error",
      content: null,
      latency_ms: 60,
      error_message: "Simulated 429 RPM rate limit on Z.ai.",
    },
  ],
  judge: {
    provider_id: "google-ai-studio",
    model_id: "gemini-3.8-flash",
    synthesis:
      "Consensus: combine explicit user_id WHERE filters with PostgreSQL FORCE RLS.",
    consensus_highlights: ["Two-layer tenant isolation prevents vector leaks."],
    disagreements: ["Panelist 3 was rate-limited; remaining 2 models concurred."],
  },
  routing_meta: {
    panel_count: 3,
    successful_panel_count: 2,
  },
};

describe("Sprint 5 Part C — Power Agents UI (Deep Research, Data/Excel & Council)", () => {
  it("Deep Research: handles pending_scan -> ready upload, blocks infected upload, and renders citations + comparison matrix", async () => {
    const user = userEvent.setup();
    const client = new PowerAgentsApiClient({ baseUrl: "http://localhost:8000" });

    // 1. Upload 1: pending_scan -> clean -> ready doc 1
    vi.spyOn(client, "uploadMedia")
      .mockResolvedValueOnce({
        asset_id: "up-pdf-1",
        thread_id: null,
        studio_type: "upload",
        direction: "uploaded",
        original_filename: "energy-2026.pdf",
        mime_type: "application/pdf",
        byte_size: 2048,
        sha256_hex: "a".repeat(64),
        scan_status: "pending_scan",
        provider_id: null,
        model_id: null,
        prompt_summary: null,
        expires_at: null,
        created_at: "2026-12-09T00:00:00Z",
        updated_at: "2026-12-09T00:00:00Z",
      })
      .mockResolvedValueOnce({
        asset_id: "up-bad-2",
        thread_id: null,
        studio_type: "upload",
        direction: "uploaded",
        original_filename: "malware.pdf",
        mime_type: "application/pdf",
        byte_size: 512,
        sha256_hex: "b".repeat(64),
        scan_status: "pending_scan",
        provider_id: null,
        model_id: null,
        prompt_summary: null,
        expires_at: null,
        created_at: "2026-12-09T00:00:00Z",
        updated_at: "2026-12-09T00:00:00Z",
      });

    vi.spyOn(client, "getMediaAsset")
      .mockResolvedValueOnce({
        asset_id: "up-pdf-1",
        thread_id: null,
        studio_type: "upload",
        direction: "uploaded",
        original_filename: "energy-2026.pdf",
        mime_type: "application/pdf",
        byte_size: 2048,
        sha256_hex: "a".repeat(64),
        scan_status: "clean",
        provider_id: null,
        model_id: null,
        prompt_summary: null,
        expires_at: null,
        created_at: "2026-12-09T00:00:00Z",
        updated_at: "2026-12-09T00:00:01Z",
      })
      .mockResolvedValueOnce({
        asset_id: "up-bad-2",
        thread_id: null,
        studio_type: "upload",
        direction: "uploaded",
        original_filename: "malware.pdf",
        mime_type: "application/pdf",
        byte_size: 512,
        sha256_hex: "b".repeat(64),
        scan_status: "infected",
        provider_id: null,
        model_id: null,
        prompt_summary: null,
        expires_at: null,
        created_at: "2026-12-09T00:00:00Z",
        updated_at: "2026-12-09T00:00:01Z",
      });

    vi.spyOn(client, "ingestResearchDocument").mockResolvedValueOnce(
      makeDoc("doc-2", "energy-2026.pdf")
    );

    vi.spyOn(client, "queryResearchDocuments").mockResolvedValueOnce({
      answer:
        "Sodium-ion grid storage costs declined 42% [1] while HVDC cut curtailment [2].",
      mode: "compare",
      citations: [
        {
          citation_index: 1,
          document_id: "doc-1",
          document_title: "grid-policy.docx",
          page_number: 2,
          section_heading: "Storage Economics",
          excerpt: "Grid storage costs declined by 42 percent.",
          similarity_score: 0.94,
        },
        {
          citation_index: 2,
          document_id: "doc-2",
          document_title: "energy-2026.pdf",
          page_number: 3,
          section_heading: "HVDC Links",
          excerpt: "Regional HVDC interconnects cut curtailment in half.",
          similarity_score: 0.89,
        },
      ],
      comparison_matrix: {
        query: "Compare grid storage findings",
        document_count: 2,
        documents: [
          {
            document_id: "doc-1",
            document_title: "grid-policy.docx",
            matched_pages: [2],
            citation_indices: [1],
            key_excerpt: "Grid storage costs declined by 42 percent.",
          },
          {
            document_id: "doc-2",
            document_title: "energy-2026.pdf",
            matched_pages: [3],
            citation_indices: [2],
            key_excerpt: "Regional HVDC interconnects cut curtailment in half.",
          },
        ],
      },
      routing_meta: {
        embedding_provider: "google-ai-studio",
        synthesis_provider: "google-ai-studio",
      },
    });

    render(
      <DeepResearchStudio
        client={client}
        pollIntervalMs={5}
        skipInitialFetch
        initialDocuments={[makeDoc("doc-1", "grid-policy.docx")]}
      />
    );

    const fileInput = screen.getByTestId("rag-file-input") as HTMLInputElement;
    await user.upload(
      fileInput,
      new File(["%PDF-1.4"], "energy-2026.pdf", { type: "application/pdf" })
    );
    await waitFor(() =>
      expect(screen.getByTestId("rag-doc-doc-2")).toBeInTheDocument()
    );

    // Infected upload is blocked cleanly
    await user.upload(
      fileInput,
      new File(["%PDF-EICAR"], "malware.pdf", { type: "application/pdf" })
    );
    await waitFor(() =>
      expect(screen.getByRole("alert")).toHaveTextContent(
        /Blocked: Malware detected/i
      )
    );

    // With 2 documents selected, Compare Documents mode unlocks and renders citations + matrix
    await user.click(screen.getByTestId("rag-mode-compare-btn"));
    await user.type(
      screen.getByLabelText("Research Question"),
      "Compare grid storage findings"
    );
    await user.click(screen.getByTestId("run-rag-query-btn"));

    await waitFor(() =>
      expect(screen.getByTestId("rag-query-result")).toBeInTheDocument()
    );
    expect(screen.getByTestId("citation-pill-1")).toHaveTextContent(
      "[1] grid-policy.docx · p. 2"
    );
    expect(screen.getByTestId("active-citation-excerpt")).toHaveTextContent(
      /Grid storage costs declined by 42 percent/i
    );
    expect(screen.getByTestId("rag-comparison-table")).toBeInTheDocument();
  });

  it("Data & Excel Analyst: scans CSV upload, renders schema profile & chart series, and exposes signed cleaned.xlsx download", async () => {
    const user = userEvent.setup();
    const client = new PowerAgentsApiClient({ baseUrl: "http://localhost:8000" });

    vi.spyOn(client, "uploadMedia").mockResolvedValueOnce({
      asset_id: "csv-asset-1",
      thread_id: null,
      studio_type: "upload",
      direction: "uploaded",
      original_filename: "revenue.csv",
      mime_type: "text/csv",
      byte_size: 256,
      sha256_hex: "c".repeat(64),
      scan_status: "clean",
      provider_id: null,
      model_id: null,
      prompt_summary: null,
      expires_at: null,
      created_at: "2026-12-09T00:00:00Z",
      updated_at: "2026-12-09T00:00:00Z",
    });
    vi.spyOn(client, "analyzeTabularData").mockResolvedValueOnce(
      SAMPLE_DATA_RESULT
    );

    render(<DataAnalystStudio client={client} pollIntervalMs={5} />);

    await user.upload(
      screen.getByTestId("data-file-input"),
      new File(["quarter,revenue\nQ1,1200\n"], "revenue.csv", {
        type: "text/csv",
      })
    );
    await waitFor(() =>
      expect(screen.getByTestId("data-scan-status")).toHaveTextContent(
        /Verified Clean/i
      )
    );

    await user.click(screen.getByTestId("run-data-analysis-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("data-schema-profile-card")).toBeInTheDocument()
    );
    expect(screen.getByTestId("sandbox-exec-badge")).toHaveTextContent(
      "Isolated Zone 5 Sandbox · 48 ms"
    );
    expect(screen.getByTestId("data-chart-chart-1")).toBeInTheDocument();
    const dlLink = screen.getByTestId("download-cleaned-xlsx-btn");
    expect(dlLink).toHaveAttribute(
      "href",
      SAMPLE_DATA_RESULT.cleaned_download_url
    );
  });

  it("Council Agent: shows <2 providers guidance banner, renders 3 panel cards with partial failure tolerance, and displays 4th Judge synthesis", async () => {
    const user = userEvent.setup();
    const client = new PowerAgentsApiClient({ baseUrl: "http://localhost:8000" });
    vi.spyOn(client, "queryCouncil").mockResolvedValueOnce(SAMPLE_COUNCIL_RESULT);

    // 1. With only 1 active key -> guidance banner + disabled submit
    const { unmount } = render(
      <CouncilStudio
        client={client}
        skipInitialFetch
        initialKeys={[THREE_ACTIVE_KEYS[0]]}
      />
    );
    expect(
      screen.getByTestId("council-insufficient-providers-banner")
    ).toBeInTheDocument();
    unmount();

    // 2. With 3 distinct active keys -> runs parallel fan-out, tolerates Panel 3 429 error, shows Judge card
    render(
      <CouncilStudio
        client={client}
        skipInitialFetch
        initialKeys={THREE_ACTIVE_KEYS}
      />
    );
    await user.type(
      screen.getByLabelText("Council Prompt"),
      "Best pgvector multi-tenant isolation design?"
    );
    await user.click(screen.getByTestId("run-council-btn"));

    await waitFor(() =>
      expect(screen.getByTestId("council-judge-card")).toBeInTheDocument()
    );
    expect(screen.getByTestId("council-panel-card-1")).toHaveTextContent(/Groq/i);
    expect(screen.getByTestId("council-panel-card-2")).toHaveTextContent(
      /Google AI Studio/i
    );
    expect(screen.getByTestId("council-panel-card-3")).toHaveTextContent(
      /Panelist unavailable/i
    );
    expect(screen.getByTestId("council-judge-card")).toHaveTextContent(
      /combine explicit user_id WHERE filters with PostgreSQL FORCE RLS/i
    );
  });
});

describe.each(["light", "dark"] as const)(
  "WCAG 2.1 AA axe accessibility checks (%s theme) — Power Agents Studios",
  (theme) => {
    it("Deep Research Studio has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const { container } = render(
        <DeepResearchStudio
          skipInitialFetch
          initialDocuments={[
            makeDoc("axe-d1", "paper-a.pdf"),
            makeDoc("axe-d2", "paper-b.pdf"),
          ]}
        />
      );
      expect((await axe.run(container)).violations).toEqual([]);
    });

    it("Data & Excel Analyst Studio (Empty & Results) has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const { container: emptyC } = render(<DataAnalystStudio />);
      expect((await axe.run(emptyC)).violations).toEqual([]);

      const { container: resC } = render(
        <DataAnalystStudio initialResult={SAMPLE_DATA_RESULT} />
      );
      expect((await axe.run(resC)).violations).toEqual([]);
    });

    it("Council Studio (3-Panel + Judge Results) has zero axe violations", async () => {
      document.documentElement.classList.toggle("dark", theme === "dark");
      const { container } = render(
        <CouncilStudio
          skipInitialFetch
          initialKeys={THREE_ACTIVE_KEYS}
          initialResult={SAMPLE_COUNCIL_RESULT}
        />
      );
      expect((await axe.run(container)).violations).toEqual([]);
    });
  }
);
