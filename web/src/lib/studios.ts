/**
 * OpenAPI-aligned Multimodal Studios & Media Safety client (Zone 1 -> Zone 3).
 *
 * Security invariants:
 * - Strictly targets VELQORA Gateway endpoints defined in docs/openapi/v1.yaml.
 * - Uses `credentials: "include"` for httpOnly __Host- session cookies and
 *   attaches in-memory / __Host-velqora_csrf `X-CSRF-Token` on all mutations.
 * - Never calls Cloudflare R2 or third-party AI providers directly without
 *   short-lived backend signed URLs, and never writes keys or tokens to Web Storage.
 */

import { ApiError, apiClient, type VelqoraApiClient } from "./api/client";
import type { ApiErrorBody } from "./api/types";

export type MediaScanStatus =
  | "pending_scan"
  | "clean"
  | "infected"
  | "scan_failed"
  | "deleted";

export type MediaStudioType =
  | "upload"
  | "image"
  | "audio_stt"
  | "audio_tts"
  | "video"
  | "storyboard";

export interface MediaAssetSummary {
  asset_id: string;
  thread_id: string | null;
  studio_type: MediaStudioType;
  direction: "uploaded" | "generated";
  original_filename: string;
  mime_type: string;
  byte_size: number;
  sha256_hex: string;
  scan_status: MediaScanStatus;
  provider_id: string | null;
  model_id: string | null;
  prompt_summary: string | null;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MediaSignedUrlResponse {
  asset_id: string;
  download_url: string;
  expires_in_seconds: number;
  expires_at: string;
  mime_type: string;
  original_filename: string;
}

export type ContentReportReason =
  | "unsafe_content"
  | "copyright"
  | "harmful"
  | "other";

export interface ContentReportCreateRequest {
  reason: ContentReportReason;
  notes?: string | null;
  takedown_immediately?: boolean;
}

export interface ContentReportResponse {
  report_id: string;
  asset_id: string;
  reason: ContentReportReason;
  notes: string | null;
  status: "open" | "taken_down" | "dismissed";
  taken_down: boolean;
  created_at: string;
  resolved_at: string | null;
}

export type ImageAspectRatio = "1:1" | "16:9" | "9:16" | "4:3";

export interface ImagePromptEnhanceRequest {
  prompt: string;
  style_preset?: string | null;
  aspect_ratio?: ImageAspectRatio;
}

export interface ImagePromptEnhanceResponse {
  original_prompt: string;
  enhanced_prompt: string;
  provider_id: string;
  model_id: string;
  velqora_meta?: Record<string, unknown> | null;
}

export interface ImageGenerateRequest {
  prompt: string;
  aspect_ratio?: ImageAspectRatio;
  style_preset?: string | null;
  model_id?: string;
  thread_id?: string | null;
  privacy_shield?: boolean;
  acknowledge_free_quota_terms?: boolean;
}

export interface ImageVariationRequest {
  prompt?: string | null;
  aspect_ratio?: ImageAspectRatio | null;
  style_preset?: string | null;
  model_id?: string;
  privacy_shield?: boolean;
  acknowledge_free_quota_terms?: boolean;
}

export interface StudioImageAssetItem {
  asset_id: string;
  asset: MediaAssetSummary;
  download_url: string;
  expires_in_seconds: number;
  expires_at: string;
  aspect_ratio: string;
  style_preset: string | null;
  provider_id: string;
  model_id: string;
  velqora_meta?: Record<string, unknown> | null;
}

export interface ImageGalleryResponse {
  items: StudioImageAssetItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface VoiceSttRequest {
  asset_id: string;
  language?: string | null;
  summarize?: boolean;
  model_id?: string;
  privacy_shield?: boolean;
}

export interface VoiceSttResponse {
  asset_id: string;
  transcript_asset_id: string;
  transcript: string;
  summary: string | null;
  action_items: string[];
  language: string | null;
  provider_id: string;
  model_id: string;
  summary_provider_id: string | null;
  summary_model_id: string | null;
  velqora_meta?: Record<string, unknown> | null;
}

export type VoiceTtsFormat = "mp3" | "wav";

export interface VoiceTtsRequest {
  text: string;
  voice_id?: string;
  format?: VoiceTtsFormat;
  model_id?: string;
  thread_id?: string | null;
  privacy_shield?: boolean;
}

export interface VoiceTtsResponse {
  asset_id: string;
  asset: MediaAssetSummary;
  download_url: string;
  expires_in_seconds: number;
  expires_at: string;
  format: VoiceTtsFormat;
  voice_id: string;
  provider_id: string;
  model_id: string;
  velqora_meta?: Record<string, unknown> | null;
}

export type VideoAspectRatio = "16:9" | "9:16" | "1:1";
export type VideoStudioMode = "auto" | "video" | "storyboard";
export type VideoJobStatus =
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "timed_out";

export interface VideoStudioJobCreateRequest {
  prompt: string;
  aspect_ratio?: VideoAspectRatio;
  duration_seconds?: number;
  model_id?: string;
  mode?: VideoStudioMode;
  fallback_to_storyboard?: boolean;
  idempotency_key?: string | null;
  max_duration_seconds?: number;
  allow_paid_escalation?: boolean;
  privacy_shield?: boolean;
  acknowledge_free_quota_terms?: boolean;
  thread_id?: string | null;
}

export interface StoryboardFrameItem {
  frame_index: number;
  scene_description: string;
  asset_id: string;
  download_url: string;
  expires_in_seconds: number;
  provider_id: string;
  model_id: string;
}

export interface VideoStudioJobResponse {
  job_id: string;
  status: VideoJobStatus;
  mode: "video" | "storyboard";
  progress_pct: number;
  prompt_summary: string;
  aspect_ratio: string;
  retry_count: number;
  max_retries: number;
  max_duration_seconds: number;
  asset_id: string | null;
  download_url: string | null;
  expires_in_seconds: number | null;
  frames: StoryboardFrameItem[];
  provider_id: string | null;
  model_id: string | null;
  error_code: string | null;
  error_message: string | null;
  velqora_meta?: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export function generateIdempotencyKey(prefix = "studio-job"): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  const rand = Math.random().toString(36).slice(2, 10);
  return `${prefix}-${Date.now()}-${rand}`;
}

export class StudiosApiClient {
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
    extra?: Record<string, string>,
    isJson = true
  ): Record<string, string> {
    const headers: Record<string, string> = {
      Accept: "application/json",
      ...extra,
    };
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

  private async requestJson<T>(
    path: string,
    options: {
      method?: "GET" | "POST" | "DELETE";
      body?: unknown;
      headers?: Record<string, string>;
    } = {}
  ): Promise<T> {
    const method = options.method ?? "GET";
    const response = await fetch(`${this.baseUrl}${path}`, {
      method,
      credentials: "include",
      headers: this.buildHeaders(method, options.headers, options.body !== undefined),
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
    return this.parseResponse<T>(response);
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
          errObj?.message ??
          `Request failed with status ${response.status}.`,
        retryAfter: Number.isFinite(retryAfter) ? retryAfter : null,
        missingCapabilities: Array.isArray(errObj?.missing_capabilities)
          ? errObj.missing_capabilities
          : [],
        compatibleModels: Array.isArray(errObj?.compatible_models)
          ? errObj.compatible_models
          : [],
        autoModeAvailable: Boolean(errObj?.auto_mode_available),
      });
    }
    return parsed as T;
  }

  // --- Media Upload, ClamAV Scan Polling & Content Takedown ---

  async uploadMedia(
    file: File,
    options?: { studioType?: MediaStudioType; threadId?: string }
  ): Promise<MediaAssetSummary> {
    const formData = new FormData();
    formData.append("file", file);
    if (options?.studioType) {
      formData.append("studio_type", options.studioType);
    }
    if (options?.threadId) {
      formData.append("thread_id", options.threadId);
    }
    const response = await fetch(`${this.baseUrl}/v1/media/upload`, {
      method: "POST",
      credentials: "include",
      headers: this.buildHeaders("POST", undefined, false),
      body: formData,
    });
    return this.parseResponse<MediaAssetSummary>(response);
  }

  getMediaAsset(assetId: string): Promise<MediaAssetSummary> {
    return this.requestJson<MediaAssetSummary>(
      `/v1/media/${encodeURIComponent(assetId)}`
    );
  }

  getMediaDownloadUrl(
    assetId: string,
    expiresIn = 300
  ): Promise<MediaSignedUrlResponse> {
    return this.requestJson<MediaSignedUrlResponse>(
      `/v1/media/${encodeURIComponent(assetId)}/download-url?expires_in=${encodeURIComponent(String(expiresIn))}`
    );
  }

  reportMediaAsset(
    assetId: string,
    payload: ContentReportCreateRequest
  ): Promise<ContentReportResponse> {
    return this.requestJson<ContentReportResponse>(
      `/v1/media/${encodeURIComponent(assetId)}/report`,
      {
        method: "POST",
        body: {
          reason: payload.reason,
          notes: payload.notes ?? null,
          takedown_immediately: payload.takedown_immediately ?? true,
        },
      }
    );
  }

  // --- Image Studio ---

  enhanceImagePrompt(
    payload: ImagePromptEnhanceRequest
  ): Promise<ImagePromptEnhanceResponse> {
    return this.requestJson<ImagePromptEnhanceResponse>(
      "/v1/studios/image/enhance-prompt",
      { method: "POST", body: payload }
    );
  }

  generateImage(payload: ImageGenerateRequest): Promise<StudioImageAssetItem> {
    return this.requestJson<StudioImageAssetItem>("/v1/studios/image/generate", {
      method: "POST",
      body: payload,
    });
  }

  generateImageVariation(
    assetId: string,
    payload: ImageVariationRequest = {}
  ): Promise<StudioImageAssetItem> {
    return this.requestJson<StudioImageAssetItem>(
      `/v1/studios/image/${encodeURIComponent(assetId)}/variations`,
      { method: "POST", body: payload }
    );
  }

  listImageGallery(params?: {
    limit?: number;
    offset?: number;
  }): Promise<ImageGalleryResponse> {
    const qs = new URLSearchParams();
    if (params?.limit !== undefined) qs.set("limit", String(params.limit));
    if (params?.offset !== undefined) qs.set("offset", String(params.offset));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return this.requestJson<ImageGalleryResponse>(
      `/v1/studios/image/gallery${suffix}`
    );
  }

  // --- Voice & Audio Studio ---

  transcribeVoice(payload: VoiceSttRequest): Promise<VoiceSttResponse> {
    return this.requestJson<VoiceSttResponse>("/v1/studios/voice/stt", {
      method: "POST",
      body: payload,
    });
  }

  synthesizeSpeech(payload: VoiceTtsRequest): Promise<VoiceTtsResponse> {
    return this.requestJson<VoiceTtsResponse>("/v1/studios/voice/tts", {
      method: "POST",
      body: payload,
    });
  }

  // --- Async Video Studio & 4-Frame Storyboard Fallback ---

  submitVideoJob(
    payload: VideoStudioJobCreateRequest,
    idempotencyKey?: string
  ): Promise<VideoStudioJobResponse> {
    const idemKey =
      idempotencyKey ?? payload.idempotency_key ?? generateIdempotencyKey("vid");
    return this.requestJson<VideoStudioJobResponse>("/v1/studios/video/jobs", {
      method: "POST",
      headers: { "Idempotency-Key": idemKey },
      body: { ...payload, idempotency_key: idemKey },
    });
  }

  getVideoJob(jobId: string): Promise<VideoStudioJobResponse> {
    return this.requestJson<VideoStudioJobResponse>(
      `/v1/studios/video/jobs/${encodeURIComponent(jobId)}`
    );
  }
}

export const studiosClient = new StudiosApiClient();
