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
