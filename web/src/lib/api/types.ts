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
    missing_capabilities?: string[];
    compatible_models?: string[];
    auto_mode_available?: boolean;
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

export interface ProviderTermBadges {
  training_policy: "zero_training" | "trains_on_free_data" | "upstream_varies" | string;
  commercial_ok: boolean;
  prototyping_only: boolean;
  quota_note: string;
  ui_badge?: string;
}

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
  provider_terms?: ProviderTermBadges;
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
  provider_terms?: ProviderTermBadges;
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

export interface ChatAttachmentMeta {
  filename: string;
  content_type?: string | null;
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
  thread_id?: string | null;
  parent_message_id?: string | null;
  continue_message_id?: string | null;
  attachments?: ChatAttachmentMeta[];
}

export interface IntentDelegationCard {
  intent: "image_gen" | "video_gen" | "data_analysis" | "audio_stt" | "audio_tts";
  target_agent: string;
  target_studio_label: string;
  has_compatible_key: boolean;
  cta_route?: string | null;
  cta_label?: string | null;
  recommended_providers?: string[];
  onboarding_route?: string | null;
  latency_ms?: number;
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
  provider_terms?: ProviderTermBadges;
  delegation?: IntentDelegationCard | null;
  thread_id?: string | null;
  user_message_id?: string | null;
  assistant_message_id?: string | null;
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

// --- Persistent Chat Folders, Threads, Branching & Search (`/v1/folders`, `/v1/threads`) ---

export interface ChatFolder {
  folder_id: string;
  name: string;
  sort_order: number;
  created_at: string;
  updated_at: string;
}

export interface ChatFolderListResponse {
  folders: ChatFolder[];
}

export interface ChatFolderCreateRequest {
  name: string;
  sort_order?: number;
}

export interface ChatFolderUpdateRequest {
  name?: string;
  sort_order?: number;
}

export interface ChatThread {
  thread_id: string;
  folder_id: string | null;
  title: string;
  agent_mode: string;
  pinned: boolean;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ChatThreadListResponse {
  threads: ChatThread[];
  total: number;
  limit: number;
  offset: number;
}

export interface ChatThreadCreateRequest {
  agent_mode?: string;
  title?: string;
  folder_id?: string | null;
}

export interface ChatThreadUpdateRequest {
  title?: string;
  folder_id?: string | null;
  pinned?: boolean;
  archived?: boolean;
}

export type ChatMessageStatus = "completed" | "streaming" | "interrupted" | "error";

export interface ChatMessageRecord {
  message_id: string;
  thread_id: string;
  parent_message_id: string | null;
  role: ChatRole;
  content: string;
  status: ChatMessageStatus;
  provider_id: string | null;
  model_id: string | null;
  provider_error_code: string | null;
  metadata_json: Record<string, unknown> & {
    delegation?: IntentDelegationCard | null;
    provider_terms?: ProviderTermBadges;
    failover_events?: VelqoraFailoverEvent[];
    failover_count?: number;
    recovered_midstream?: boolean;
    tier?: string;
    agent_mode?: string;
  };
  created_at: string;
}

export interface ChatThreadDetailResponse {
  thread: ChatThread;
  messages: ChatMessageRecord[];
  branch_groups: Record<string, string[]>;
}

export interface ChatMessageBranchRequest {
  content: string;
  role?: ChatRole;
  metadata_json?: Record<string, unknown>;
}
