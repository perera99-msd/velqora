/**
 * OpenAPI-aligned Power Agents API Client (Zone 1 -> Zone 3 / Zone 5).
 *
 * Covers:
 * - Deep Research & Document (RAG) Agent (`/v1/agents/research/*`)
 * - Data & Excel Analyst Agent (`/v1/agents/data/analyze`)
 * - 3-Model Parallel Council / Consensus Agent (`/v1/agents/council/query`)
 *
 * Security invariants:
 * - Uses `credentials: "include"` for httpOnly __Host- session cookies.
 * - Attaches in-memory / __Host-velqora_csrf `X-CSRF-Token` on state mutations.
 * - Never executes untrusted Python/CSV formulas in the browser and never writes
 *   API keys or session tokens to localStorage/sessionStorage.
 */

import { ApiError, apiClient, type VelqoraApiClient } from "./api/client";
import type { ApiErrorBody } from "./api/types";
import type { MediaAssetSummary, MediaScanStatus, MediaStudioType } from "./studios";

// --- Deep Research & Document (RAG) Types ---

export interface RagDocumentIngestRequest {
  asset_id: string;
  thread_id?: string | null;
  title?: string | null;
  privacy_shield?: boolean;
}

export interface RagDocumentSummary {
  document_id: string;
  asset_id: string;
  thread_id: string | null;
  title: string;
  mime_type: string;
  page_count: number;
  chunk_count: number;
  embedding_provider: string;
  embedding_model: string;
  status: "indexing" | "ready" | "failed";
  created_at: string;
  updated_at: string;
}

export interface RagDocumentListResponse {
  documents: RagDocumentSummary[];
  total: number;
}

export type RagQueryMode = "synthesis" | "compare";

export interface RagQueryRequest {
  query: string;
  document_ids?: string[] | null;
  mode?: RagQueryMode;
  top_k?: number;
  privacy_shield?: boolean;
  allow_paid_escalation?: boolean;
}

export interface RagCitationItem {
  citation_index: number;
  document_id: string;
  document_title: string;
  page_number: number;
  section_heading?: string | null;
  excerpt: string;
  similarity_score: number;
}

export interface RagComparisonDocumentRow {
  document_id: string;
  document_title: string;
  matched_pages: number[];
  citation_indices: number[];
  key_excerpt: string;
}

export interface RagComparisonMatrix {
  query: string;
  document_count: number;
  documents: RagComparisonDocumentRow[];
}

export interface RagQueryResponse {
  answer: string;
  mode: RagQueryMode;
  citations: RagCitationItem[];
  comparison_matrix: RagComparisonMatrix | null;
  routing_meta: {
    embedding_provider?: string | null;
    embedding_model?: string | null;
    rerank_provider?: string | null;
    rerank_model?: string | null;
    synthesis_provider?: string | null;
    synthesis_model?: string | null;
    provider_terms?: {
      ui_badge?: string;
      commercial_ok?: boolean;
      training_policy?: string;
    } | null;
    failover_events?: Array<Record<string, unknown>>;
  };
}

// --- Data & Excel Analyst Types ---

export interface DataAnalyzeRequest {
  asset_id: string;
  prompt: string;
  thread_id?: string | null;
  privacy_shield?: boolean;
  allow_paid_escalation?: boolean;
}

export interface DataColumnProfile {
  name: string;
  dtype: string;
  null_count: number;
  sample_values: Array<string | number | boolean | null>;
}

export interface DataSchemaProfile {
  filename: string;
  row_count: number;
  column_count: number;
  columns: DataColumnProfile[];
  sample_rows: Array<Record<string, unknown>>;
}

export interface DataChartSpec {
  chart_id: string;
  title: string;
  chart_type: "bar" | "line" | "area" | "pie";
  x_key: string;
  y_keys: string[];
  data: Array<Record<string, unknown>>;
}

export interface DataAnalyzeResponse {
  asset_id: string;
  schema_profile: DataSchemaProfile;
  summary: {
    headline?: string;
    row_count?: number;
    cleaned_rows?: number;
    dropped_empty_rows?: number;
    numeric_stats?: Record<
      string,
      {
        count: number;
        sum: number;
        mean: number;
        min: number;
        max: number;
      }
    >;
    [key: string]: unknown;
  };
  charts: DataChartSpec[];
  cleaned_asset_id: string;
  cleaned_download_url: string;
  cleaned_expires_in_seconds: number;
  execution_ms: number;
  sandbox_backend: string;
  routing_meta: Record<string, unknown>;
}

// --- 3-Model Parallel Council Types ---

export interface CouncilQueryRequest {
  prompt: string;
  system_prompt?: string | null;
  privacy_shield?: boolean;
  allow_paid_escalation?: boolean;
  panel_size?: number;
}

export interface CouncilPanelResponseItem {
  slot: number;
  provider_id: string;
  model_id: string;
  status: "ok" | "error" | "timeout";
  content: string | null;
  latency_ms: number;
  error_message: string | null;
}

export interface CouncilJudgeResult {
  provider_id: string;
  model_id: string;
  synthesis: string;
  consensus_highlights: string[];
  disagreements: string[];
}

export interface CouncilQueryResponse {
  responses: CouncilPanelResponseItem[];
  judge: CouncilJudgeResult;
  routing_meta: {
    panel_count?: number;
    successful_panel_count?: number;
    distinct_providers?: string[];
    judge_provider_id?: string;
    judge_model_id?: string;
    [key: string]: unknown;
  };
}

export class PowerAgentsApiClient {
  private readonly baseUrl: string;
  private readonly authClient: VelqoraApiClient;

  constructor(options?: { baseUrl?: string; authClient?: VelqoraApiClient }) {
    this.baseUrl = (
      options?.baseUrl ??
      process.env.NEXT_PUBLIC_API_BASE_URL ??
      "http://localhost:8000"
    ).replace(/\/+$/, "");
    this.authClient = options?.authClient ?? apiClient;
  }

  private buildHeaders(
    method: string,
    isJson = true
  ): Record<string, string> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (isJson) {
      headers["Content-Type"] = "application/json";
    }
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method.toUpperCase())) {
      const csrf = this.authClient.getCsrfToken();
      if (csrf) {
        headers["X-CSRF-Token"] = csrf;
      }
    }
    return headers;
  }

  private async parseResponse<T>(response: Response): Promise<T> {
    const text = await response.text();
    let parsed: unknown = null;
    if (text) {
      try {
        parsed = JSON.parse(text);
      } catch {
        parsed = null;
      }
    }
    if (!response.ok) {
      const errBody = parsed as ApiErrorBody | null;
      const errObj = errBody?.error;
      const retryHeader = response.headers.get("Retry-After");
      const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;
      throw new ApiError({
        status: response.status,
        code: errObj?.code ?? `HTTP_${response.status}`,
        message:
          errObj?.message ?? `Request failed with status ${response.status}.`,
        retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
      });
    }
    return parsed as T;
  }

  private async requestJson<T>(
    path: string,
    options: { method?: "GET" | "POST" | "DELETE"; body?: unknown } = {}
  ): Promise<T> {
    const method = options.method ?? "GET";
    const response = await fetch(`${this.baseUrl}${path}`, {
      method,
      credentials: "include",
      headers: this.buildHeaders(method, options.body !== undefined),
      body:
        options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
    return this.parseResponse<T>(response);
  }

  // --- Shared Media Upload + ClamAV Scan Polling ---

  async uploadMedia(
    file: File,
    studioType: MediaStudioType = "upload"
  ): Promise<MediaAssetSummary> {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("studio_type", studioType);
    const response = await fetch(`${this.baseUrl}/v1/media/upload`, {
      method: "POST",
      credentials: "include",
      headers: this.buildHeaders("POST", false),
      body: formData,
    });
    return this.parseResponse<MediaAssetSummary>(response);
  }

  getMediaAsset(assetId: string): Promise<MediaAssetSummary> {
    return this.requestJson<MediaAssetSummary>(
      `/v1/media/${encodeURIComponent(assetId)}`
    );
  }

  async uploadAndPollCleanMedia(
    file: File,
    options?: {
      pollIntervalMs?: number;
      maxAttempts?: number;
      onScanStatus?: (status: MediaScanStatus) => void;
    }
  ): Promise<{ asset: MediaAssetSummary; finalStatus: MediaScanStatus }> {
    const pollMs = options?.pollIntervalMs ?? 1000;
    const maxAttempts = options?.maxAttempts ?? 20;
    let current = await this.uploadMedia(file, "upload");
    options?.onScanStatus?.(current.scan_status);

    for (
      let attempt = 0;
      attempt < maxAttempts && current.scan_status === "pending_scan";
      attempt += 1
    ) {
      await new Promise((resolve) => setTimeout(resolve, pollMs));
      current = await this.getMediaAsset(current.asset_id);
      options?.onScanStatus?.(current.scan_status);
    }

    return { asset: current, finalStatus: current.scan_status };
  }

  // --- Deep Research & Document (RAG) ---

  ingestResearchDocument(
    payload: RagDocumentIngestRequest
  ): Promise<RagDocumentSummary> {
    return this.requestJson<RagDocumentSummary>(
      "/v1/agents/research/documents",
      { method: "POST", body: payload }
    );
  }

  listResearchDocuments(): Promise<RagDocumentListResponse> {
    return this.requestJson<RagDocumentListResponse>(
      "/v1/agents/research/documents"
    );
  }

  deleteResearchDocument(
    documentId: string
  ): Promise<{ document_id: string; deleted: boolean }> {
    return this.requestJson<{ document_id: string; deleted: boolean }>(
      `/v1/agents/research/documents/${encodeURIComponent(documentId)}`,
      { method: "DELETE" }
    );
  }

  queryResearchDocuments(
    payload: RagQueryRequest
  ): Promise<RagQueryResponse> {
    return this.requestJson<RagQueryResponse>("/v1/agents/research/query", {
      method: "POST",
      body: payload,
    });
  }

  // --- Data & Excel Analyst ---

  analyzeTabularData(
    payload: DataAnalyzeRequest
  ): Promise<DataAnalyzeResponse> {
    return this.requestJson<DataAnalyzeResponse>("/v1/agents/data/analyze", {
      method: "POST",
      body: payload,
    });
  }

  // --- Council / Consensus Agent ---

  queryCouncil(payload: CouncilQueryRequest): Promise<CouncilQueryResponse> {
    return this.requestJson<CouncilQueryResponse>("/v1/agents/council/query", {
      method: "POST",
      body: payload,
    });
  }
}

export const powerAgentsClient = new PowerAgentsApiClient();
