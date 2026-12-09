/**
 * Typed API client for VELQORA Platform Operations (Sprint 6).
 *
 * Covers:
 * - Virtual Developer Keys (`/v1/virtual-keys*`)
 * - User Quota & Health (`/v1/quota/summary`)
 * - Routing Settings (`/v1/settings/routing`)
 * - Provider Status (`/v1/status`, `/v1/status/providers`)
 * - Internal Ops Telemetry (`/v1/ops/telemetry`)
 *
 * Security invariants:
 * - Uses `credentials: "include"` for httpOnly session cookies.
 * - Keeps CSRF token and re-auth grant strictly in process memory.
 * - Never stores tokens, keys, or secrets in localStorage/sessionStorage.
 */

import { apiClient, type ReauthPromptHandler, type VelqoraApiClient } from "./api/client";

export type VirtualKeyScope = "chat.completions" | "models.read";

export interface VirtualKeyCreateRequest {
  name: string;
  scopes: VirtualKeyScope[];
  allowed_agent_modes?: string[] | null;
  rpm_limit?: number;
  expires_in_days?: number | null;
  expires_at?: string | null;
}

export interface VirtualKeyCreateResponse {
  virtual_key_id: string;
  key_prefix: string;
  token: string;
  secret_shown_once: true;
  name: string;
  scopes: VirtualKeyScope[];
  allowed_agent_modes: string[] | null;
  rpm_limit: number;
  expires_at: string | null;
  created_at: string;
}

export interface VirtualKeyListItem {
  virtual_key_id: string;
  key_prefix: string;
  name: string;
  scopes: VirtualKeyScope[];
  allowed_agent_modes: string[] | null;
  rpm_limit: number;
  last_used_at: string | null;
  expires_at: string | null;
  status: "active" | "revoked" | "expired";
  created_at: string;
}

export interface VirtualKeyListResponse {
  virtual_keys: VirtualKeyListItem[];
}

export interface VirtualKeyRevokeResponse {
  virtual_key_id: string;
  status: "revoked";
  revoked_at: string;
}

export interface RoutingSettingsResponse {
  allow_paid_escalation: boolean;
  privacy_shield: boolean;
  updated_at: string;
}

export interface RoutingSettingsPatchRequest {
  allow_paid_escalation?: boolean;
  privacy_shield?: boolean;
}

export interface QuotaKeyHealth {
  active_keys: number;
  revoked_keys: number;
  expiring_soon_keys: number;
}

export interface QuotaCooldownTimer {
  remaining_seconds: number;
  until: string;
}

export interface QuotaTierBreakdown {
  tier_1: { keys: number; requests_remaining: number };
  tier_2: { keys: number; requests_remaining: number };
  tier_3: { keys: number; requests_remaining: number };
  tier_4: { keys: number; requests_remaining: number };
}

export interface QuotaVirtualKeyUsage {
  total_virtual_keys: number;
  active_virtual_keys: number;
  requests_today: number;
}

export interface QuotaPaidEscalation {
  enabled: boolean;
  tier: string;
  expires_at: string | null;
}

export interface QuotaSummaryResponse {
  user_id: string;
  key_health: QuotaKeyHealth;
  cooldown_timers: Record<string, QuotaCooldownTimer>;
  tier_breakdown: QuotaTierBreakdown;
  virtual_key_usage: QuotaVirtualKeyUsage;
  paid_escalation: QuotaPaidEscalation;
}

export interface ProviderStatusItem {
  provider_id: string;
  status: "operational" | "degraded" | "outage" | "deprecated";
  canary_latency_ms: number | null;
}

export interface StatusResponse {
  status: "operational" | "degraded" | "outage";
  providers: ProviderStatusItem[];
  last_canary_at: string | null;
}

export interface OpsTelemetryMetrics {
  ttft_ms_summary?: { p50_ms: number; p95_ms: number };
  tokens_per_sec_summary?: { p50: number; avg: number };
  failover_rate_overall?: number;
  "429_rate_by_provider"?: Record<string, { count_429: number; rate: number }>;
  ttft_ms_p50?: number;
  ttft_ms_p95?: number;
  tokens_per_sec?: number;
  failover_rate?: number;
  rate_429_by_provider?: Record<string, number>;
  key_broker_decrypt_rate: number;
  active_alerts?: Array<string | { message?: string; alert?: string; [key: string]: unknown }>;
}

export interface OpsTelemetryResponse {
  metrics: OpsTelemetryMetrics;
  timestamp: string;
  active_alerts?: Array<string | { message?: string; alert?: string; [key: string]: unknown }>;
}

export class PlatformOpsClient {
  private readonly api: VelqoraApiClient;

  constructor(api?: VelqoraApiClient) {
    this.api = api ?? apiClient;
  }

  setReauthHandler(handler: ReauthPromptHandler): void {
    this.api.setReauthHandler(handler);
  }

  // --- Virtual Developer Keys ---

  async listVirtualKeys(): Promise<VirtualKeyListResponse> {
    return this.api.request<VirtualKeyListResponse>("/v1/virtual-keys", {
      method: "GET",
    });
  }

  async createVirtualKey(
    body: VirtualKeyCreateRequest
  ): Promise<VirtualKeyCreateResponse> {
    return this.api.request<VirtualKeyCreateResponse>("/v1/virtual-keys", {
      method: "POST",
      body,
      includeReauth: true,
    });
  }

  async revokeVirtualKey(virtualKeyId: string): Promise<VirtualKeyRevokeResponse> {
    return this.api.request<VirtualKeyRevokeResponse>(
      `/v1/virtual-keys/${encodeURIComponent(virtualKeyId)}`,
      {
        method: "DELETE",
        includeReauth: true,
      }
    );
  }

  // --- Routing Settings ---

  async getRoutingSettings(): Promise<RoutingSettingsResponse> {
    return this.api.request<RoutingSettingsResponse>("/v1/settings/routing", {
      method: "GET",
    });
  }

  async updateRoutingSettings(
    body: RoutingSettingsPatchRequest
  ): Promise<RoutingSettingsResponse> {
    return this.api.request<RoutingSettingsResponse>("/v1/settings/routing", {
      method: "PATCH",
      body,
    });
  }

  // --- User Quota & Health ---

  async getQuotaSummary(): Promise<QuotaSummaryResponse> {
    return this.api.request<QuotaSummaryResponse>("/v1/quota/summary", {
      method: "GET",
    });
  }

  // --- Provider Status (Public) ---

  async getProviderStatus(): Promise<StatusResponse> {
    return this.api.request<StatusResponse>("/v1/status", {
      method: "GET",
    });
  }

  async getProviderStatusList(): Promise<{ updated_at: string; providers: ProviderStatusItem[] }> {
    return this.api.request<{ updated_at: string; providers: ProviderStatusItem[] }>(
      "/v1/status/providers",
      { method: "GET" }
    );
  }

  // --- Internal Ops Telemetry ---

  async getOpsTelemetry(): Promise<OpsTelemetryResponse> {
    return this.api.request<OpsTelemetryResponse>("/v1/ops/telemetry", {
      method: "GET",
    });
  }
}

export const platformOpsClient = new PlatformOpsClient();

export const listVirtualKeys = () => platformOpsClient.listVirtualKeys();
export const createVirtualKey = (body: VirtualKeyCreateRequest) => platformOpsClient.createVirtualKey(body);
export const revokeVirtualKey = (id: string) => platformOpsClient.revokeVirtualKey(id);
export const getRoutingSettings = () => platformOpsClient.getRoutingSettings();
export const updateRoutingSettings = (body: RoutingSettingsPatchRequest) => platformOpsClient.updateRoutingSettings(body);
export const getQuotaSummary = () => platformOpsClient.getQuotaSummary();
export const getProviderStatus = () => platformOpsClient.getProviderStatus();
export const getOpsTelemetry = () => platformOpsClient.getOpsTelemetry();
