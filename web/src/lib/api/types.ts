/**
 * OpenAPI 3.1 aligned TypeScript types for VELQORA Gateway API (`docs/openapi/v1.yaml`).
 * Keep strictly synchronized with `docs/openapi/v1.yaml` and `docs/API_CONTRACTS.md`.
 */

export interface ApiErrorBody {
  error?: {
    code?: string;
    message?: string;
    request_id?: string;
    fields?: string[];
  };
  detail?: string;
}

export interface GenericMessageResponse {
  message: string;
}

export interface SignupRequest {
  email: string;
  password: string;
  turnstile_token: string;
}

export interface VerifyEmailRequest {
  token: string;
}

export interface LoginRequest {
  email: string;
  password: string;
  turnstile_token: string;
  totp_code?: string | null;
}

export interface LoginResponse {
  user_id: string;
  csrf_token: string;
  mfa_required: boolean;
}

export interface PasswordResetRequestBody {
  email: string;
  turnstile_token: string;
}

export interface PasswordResetConfirmBody {
  token: string;
  new_password: string;
}

export interface TotpEnrollResponse {
  provisioning_uri: string;
  issuer: string;
}

export interface TotpVerifyRequest {
  code: string;
}

export interface TotpVerifyResponse {
  mfa_enabled: boolean;
  csrf_token: string;
}

export interface TotpDisableRequest {
  code: string;
}

export interface PasskeyOptionsResponse {
  challenge_id: string;
  options: Record<string, unknown>;
}

export interface PasskeyRegisterVerifyRequest {
  challenge_id: string;
  label?: string;
  credential: Record<string, unknown>;
}

export interface PasskeySummary {
  passkey_id: string;
  label: string;
  created_at: string;
}

export interface PasskeyAuthenticateOptionsRequest {
  email?: string | null;
}

export interface PasskeyAuthenticateVerifyRequest {
  challenge_id: string;
  credential: Record<string, unknown>;
}

export interface SessionSummary {
  session_id: string;
  mfa_verified: boolean;
  user_agent: string | null;
  ip_address: string | null;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  is_current: boolean;
}

export interface SessionListResponse {
  sessions: SessionSummary[];
}

export type ReauthMethod = "password" | "totp" | "passkey";

export interface ReauthRequest {
  method: ReauthMethod;
  assertion: string;
  challenge_id?: string | null;
  credential?: Record<string, unknown> | null;
}

export interface ReauthResponse {
  reauth_token: string;
  expires_in_seconds: number;
  csrf_token: string;
}

export type KeyStatus = "active" | "invalid" | "deleted";

export interface KeyMetadata {
  key_id: string;
  provider_id: string;
  masked_preview: string;
  fingerprint: string;
  status: KeyStatus;
  created_at: string;
  key_version?: number;
  dek_version?: number;
}

export interface KeyListResponse {
  keys: KeyMetadata[];
}

export interface StoreKeyRequest {
  provider_id: string;
  api_key: string;
  label?: string | null;
}

export interface ReplaceKeyRequest {
  api_key: string;
}

export interface DeleteKeyResponse {
  key_id: string;
  deleted: boolean;
}

export interface ShredAllRequest {
  confirmation: string;
}

export interface ShredAllResponse {
  shredded: boolean;
  deleted_keys_count: number;
}

export type KeyTestOutcome =
  | "ok"
  | "invalid"
  | "rate_limited"
  | "provider_error"
  | "timeout";

export interface KeyTestResponse {
  outcome: KeyTestOutcome;
  message: string;
}

// --- Model & Provider Catalog (`GET /v1/models`) ---

export interface CatalogModelItem {
  model_id: string;
  display_name: string;
  provider_id: string;
  provider_name: string;
  tier: string;
  capabilities: string[];
  context_window: number | null;
  default_enabled: boolean;
  user_has_key: boolean;
  user_key_status: "active" | "invalid" | "none";
  privacy_and_terms?: Record<string, unknown>;
}

export interface CatalogProviderItem {
  provider_id: string;
  display_name: string;
  tier: string;
  region?: string;
  adapter: string;
  zero_key_pool: boolean;
  paid_only: boolean;
  user_has_key: boolean;
  user_key_status: "active" | "invalid" | "none";
  privacy_and_terms?: Record<string, unknown>;
  rate_limits?: Record<string, unknown>;
  models: CatalogModelItem[];
}

export interface ModelCatalogResponse {
  catalog_version: string;
  schema_version: string;
  providers: CatalogProviderItem[];
  models: CatalogModelItem[];
}

// --- Auto-Routed Streaming Chat Completions (`POST /v1/chat/completions`) ---

export type ChatRole = "system" | "user" | "assistant" | "tool";

export interface ChatMessagePayload {
  role: ChatRole;
  content: string;
}

export interface ChatCompletionRequest {
  model: string;
  messages: ChatMessagePayload[];
  stream: boolean;
  temperature?: number;
  max_tokens?: number;
  agent_mode?: string;
  privacy_shield?: boolean;
  allow_paid_escalation?: boolean;
}

export interface VelqoraFailoverEvent {
  from_provider_id: string;
  from_model_id: string;
  reason: string;
  status_code?: number | null;
  retry_after_seconds?: number | null;
}

export interface VelqoraRouteMeta {
  provider_id: string;
  model_id: string;
  tier: string;
  agent_mode: string;
  failover_count: number;
  recovered_midstream: boolean;
  failover_events: VelqoraFailoverEvent[];
}

export interface ChatCompletionResponse {
  id: string;
  object: "chat.completion";
  created: number;
  model: string;
  choices: Array<{
    index: number;
    message: {
      role: string;
      content: string;
    };
    finish_reason: string | null;
  }>;
  usage?: {
    prompt_tokens: number;
    completion_tokens: number;
    total_tokens: number;
  };
  velqora_meta: VelqoraRouteMeta;
}
