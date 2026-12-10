/**
 * OpenAPI-aligned Gateway API client for VELQORA (Zone 1 -> Zone 3).
 *
 * Security invariants:
 * - Never stores session tokens, CSRF tokens, re-auth grants, or API keys in
 *   localStorage or sessionStorage.
 * - Uses `credentials: "include"` for httpOnly/__Host- session cookies.
 * - Keeps CSRF token and ephemeral re-auth grant strictly in process memory.
 * - Never calls external AI providers directly from the browser.
 */

import type {
  ApiErrorBody,
  ChatCompletionRequest,
  ChatFolder,
  ChatFolderCreateRequest,
  ChatFolderListResponse,
  ChatFolderUpdateRequest,
  ChatMessageBranchRequest,
  ChatMessageRecord,
  ChatThread,
  ChatThreadCreateRequest,
  ChatThreadDetailResponse,
  ChatThreadListResponse,
  ChatThreadUpdateRequest,
  DeleteKeyResponse,
  GenericMessageResponse,
  KeyListResponse,
  KeyMetadata,
  KeyTestResponse,
  LoginRequest,
  LoginResponse,
  ModelCatalogResponse,
  PasskeyAuthenticateOptionsRequest,
  PasskeyAuthenticateVerifyRequest,
  PasskeyOptionsResponse,
  PasskeyRegisterVerifyRequest,
  PasskeySummary,
  PasswordResetConfirmBody,
  PasswordResetRequestBody,
  ReauthRequest,
  ReauthResponse,
  ReplaceKeyRequest,
  SessionListResponse,
  ShredAllRequest,
  ShredAllResponse,
  SignupRequest,
  StoreKeyRequest,
  TotpDisableRequest,
  TotpEnrollResponse,
  TotpVerifyRequest,
  TotpVerifyResponse,
  VerifyEmailRequest,
} from "./types";
import { parseSseStream, type SseStreamCallbacks } from "./sse-stream";

const STATE_CHANGING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfter: number | null;
  readonly reauthRequired: boolean;
  readonly missingCapabilities: string[];
  readonly compatibleModels: string[];
  readonly autoModeAvailable: boolean;

  constructor(params: {
    status: number;
    code: string;
    message: string;
    retryAfter?: number | null;
    reauthRequired?: boolean;
    missingCapabilities?: string[];
    compatibleModels?: string[];
    autoModeAvailable?: boolean;
  }) {
    super(params.message);
    this.name = "ApiError";
    this.status = params.status;
    this.code = params.code;
    this.retryAfter = params.retryAfter ?? null;
    this.reauthRequired = params.reauthRequired ?? false;
    this.missingCapabilities = params.missingCapabilities ?? [];
    this.compatibleModels = params.compatibleModels ?? [];
    this.autoModeAvailable = params.autoModeAvailable ?? false;
  }
}

export type ReauthPromptHandler = () => Promise<string | null>;

function readCsrfCookie(): string | null {
  if (typeof document === "undefined") {
    return null;
  }
  const cookies = document.cookie.split(";").map((part) => part.trim());
  for (const cookie of cookies) {
    if (cookie.startsWith("__Host-velqora_csrf=")) {
      return decodeURIComponent(cookie.slice("__Host-velqora_csrf=".length));
    }
  }
  return null;
}

function isReauthError(status: number, code: string, message: string): boolean {
  if (status !== 403) {
    return false;
  }
  const combined = `${code} ${message}`.toLowerCase();
  return (
    combined.includes("re-auth") ||
    combined.includes("reauth") ||
    combined.includes("step-up")
  );
}

export class VelqoraApiClient {
  private readonly baseUrl: string;
  private csrfToken: string | null = null;
  private reauthToken: string | null = null;
  private reauthHandler: ReauthPromptHandler | null = null;

  constructor(baseUrl?: string) {
    this.baseUrl = (
      baseUrl ??
      process.env.NEXT_PUBLIC_API_BASE_URL ??
      "http://localhost:8000"
    ).replace(/\/+$/, "");
  }

  setCsrfToken(token: string | null): void {
    this.csrfToken = token;
  }

  getCsrfToken(): string | null {
    return this.csrfToken ?? readCsrfCookie();
  }

  setReauthToken(token: string | null): void {
    this.reauthToken = token;
  }

  setReauthHandler(handler: ReauthPromptHandler | null): void {
    this.reauthHandler = handler;
  }

  clearVolatileTokens(): void {
    this.csrfToken = null;
    this.reauthToken = null;
  }

  async request<T>(
    path: string,
    init: {
      method?: string;
      body?: unknown;
      includeReauth?: boolean;
      allowReauthRetry?: boolean;
    } = {}
  ): Promise<T> {
    const method = (init.method ?? "GET").toUpperCase();
    const headers: Record<string, string> = {
      Accept: "application/json",
    };

    if (init.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }

    if (STATE_CHANGING_METHODS.has(method)) {
      const csrf = this.getCsrfToken();
      if (csrf) {
        headers["X-CSRF-Token"] = csrf;
      }
    }

    if (init.includeReauth && this.reauthToken) {
      headers["X-Reauth-Token"] = this.reauthToken;
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers,
        credentials: "include",
        body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      });
    } catch {
      throw new ApiError({
        status: 0,
        code: "NETWORK_ERROR",
        message: "Unable to reach the VELQORA server. Please try again.",
      });
    }

    const retryHeader = response.headers.get("retry-after");
    const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;

    let parsed: unknown = null;
    const contentType = response.headers.get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      try {
        parsed = await response.json();
      } catch {
        parsed = null;
      }
    }

    if (!response.ok) {
      const errBody = (parsed ?? {}) as ApiErrorBody;
      const code = errBody.error?.code ?? `HTTP_${response.status}`;
      const message =
        errBody.error?.message ??
        errBody.detail ??
        "Request could not be completed.";
      const needsReauth = isReauthError(response.status, code, message);

      if (
        needsReauth &&
        init.allowReauthRetry !== false &&
        this.reauthHandler !== null
      ) {
        this.reauthToken = null;
        const freshToken = await this.reauthHandler();
        if (freshToken) {
          this.reauthToken = freshToken;
          return this.request<T>(path, {
            ...init,
            includeReauth: true,
            allowReauthRetry: false,
          });
        }
      }

      throw new ApiError({
        status: response.status,
        code,
        message,
        retryAfter: Number.isNaN(retryAfter) ? null : retryAfter,
        reauthRequired: needsReauth,
        missingCapabilities: errBody.error?.missing_capabilities ?? [],
        compatibleModels: errBody.error?.compatible_models ?? [],
        autoModeAvailable: errBody.error?.auto_mode_available ?? false,
      });
    }

    return parsed as T;
  }

  async requestBlob(
    path: string,
    init: {
      method?: string;
      includeReauth?: boolean;
      allowReauthRetry?: boolean;
    } = {}
  ): Promise<{ blob: Blob; filename: string }> {
    const method = (init.method ?? "GET").toUpperCase();
    const headers: Record<string, string> = {
      Accept: "application/zip, application/octet-stream, application/json",
    };

    if (STATE_CHANGING_METHODS.has(method)) {
      const csrf = this.getCsrfToken();
      if (csrf) {
        headers["X-CSRF-Token"] = csrf;
      }
    }

    if (init.includeReauth && this.reauthToken) {
      headers["X-Reauth-Token"] = this.reauthToken;
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers,
        credentials: "include",
      });
    } catch {
      throw new ApiError({
        status: 0,
        code: "NETWORK_ERROR",
        message: "Unable to reach the VELQORA server. Please try again.",
      });
    }

    const retryHeader = response.headers.get("retry-after");
    const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;

    if (!response.ok) {
      let parsed: unknown = null;
      const contentType = response.headers.get("content-type") ?? "";
      if (contentType.includes("application/json")) {
        try {
          parsed = await response.json();
        } catch {
          parsed = null;
        }
      }
      const errBody = (parsed ?? {}) as ApiErrorBody;
      const code = errBody.error?.code ?? `HTTP_${response.status}`;
      const message =
        errBody.error?.message ??
        errBody.detail ??
        "Request could not be completed.";
      const needsReauth = isReauthError(response.status, code, message);

      if (
        needsReauth &&
        init.allowReauthRetry !== false &&
        this.reauthHandler !== null
      ) {
        this.reauthToken = null;
        const freshToken = await this.reauthHandler();
        if (freshToken) {
          this.reauthToken = freshToken;
          return this.requestBlob(path, {
            ...init,
            includeReauth: true,
            allowReauthRetry: false,
          });
        }
      }

      throw new ApiError({
        status: response.status,
        code,
        message,
        retryAfter: Number.isNaN(retryAfter) ? null : retryAfter,
        reauthRequired: needsReauth,
        missingCapabilities: errBody.error?.missing_capabilities ?? [],
        compatibleModels: errBody.error?.compatible_models ?? [],
        autoModeAvailable: errBody.error?.auto_mode_available ?? false,
      });
    }

    const disposition = response.headers.get("content-disposition") ?? "";
    const match = /filename="?([^";]+)"?/i.exec(disposition);
    const filename = match?.[1]?.trim() || "velqora-gdpr-export.zip";
    return {
      blob: await response.blob(),
      filename,
    };
  }

  // --- Auth ---

  signup(body: SignupRequest): Promise<GenericMessageResponse> {
    return this.request("/v1/auth/signup", { method: "POST", body });
  }

  verifyEmail(body: VerifyEmailRequest): Promise<GenericMessageResponse> {
    return this.request("/v1/auth/verify-email", { method: "POST", body });
  }

  async login(body: LoginRequest): Promise<LoginResponse> {
    const res = await this.request<LoginResponse>("/v1/auth/login", {
      method: "POST",
      body,
    });
    this.csrfToken = res.csrf_token;
    return res;
  }

  async logout(): Promise<GenericMessageResponse> {
    const res = await this.request<GenericMessageResponse>("/v1/auth/logout", {
      method: "POST",
    });
    this.clearVolatileTokens();
    return res;
  }

  async logoutAll(): Promise<GenericMessageResponse> {
    const res = await this.request<GenericMessageResponse>(
      "/v1/auth/logout-all",
      { method: "POST" }
    );
    this.clearVolatileTokens();
    return res;
  }

  requestPasswordReset(
    body: PasswordResetRequestBody
  ): Promise<GenericMessageResponse> {
    return this.request("/v1/auth/password-reset/request", {
      method: "POST",
      body,
    });
  }

  confirmPasswordReset(
    body: PasswordResetConfirmBody
  ): Promise<GenericMessageResponse> {
    return this.request("/v1/auth/password-reset/confirm", {
      method: "POST",
      body,
    });
  }

  // --- TOTP MFA ---

  enrollTotp(): Promise<TotpEnrollResponse> {
    return this.request("/v1/auth/totp/enroll", { method: "POST" });
  }

  async verifyTotp(body: TotpVerifyRequest): Promise<TotpVerifyResponse> {
    const res = await this.request<TotpVerifyResponse>("/v1/auth/totp/verify", {
      method: "POST",
      body,
    });
    this.csrfToken = res.csrf_token;
    return res;
  }

  disableTotp(body: TotpDisableRequest): Promise<{ mfa_enabled: boolean }> {
    return this.request("/v1/auth/totp/disable", { method: "POST", body });
  }

  // --- Passkeys ---

  passkeyRegisterOptions(): Promise<PasskeyOptionsResponse> {
    return this.request("/v1/auth/passkeys/register/options", {
      method: "POST",
    });
  }

  passkeyRegisterVerify(
    body: PasskeyRegisterVerifyRequest
  ): Promise<PasskeySummary> {
    return this.request("/v1/auth/passkeys/register/verify", {
      method: "POST",
      body,
    });
  }

  passkeyAuthenticateOptions(
    body: PasskeyAuthenticateOptionsRequest = {}
  ): Promise<PasskeyOptionsResponse> {
    return this.request("/v1/auth/passkeys/authenticate/options", {
      method: "POST",
      body,
    });
  }

  async passkeyAuthenticateVerify(
    body: PasskeyAuthenticateVerifyRequest
  ): Promise<LoginResponse> {
    const res = await this.request<LoginResponse>(
      "/v1/auth/passkeys/authenticate/verify",
      { method: "POST", body }
    );
    this.csrfToken = res.csrf_token;
    return res;
  }

  deletePasskey(passkeyId: string): Promise<{ deleted: boolean }> {
    return this.request(`/v1/auth/passkeys/${encodeURIComponent(passkeyId)}`, {
      method: "DELETE",
    });
  }

  // --- Sessions & Step-Up Re-Auth ---

  listSessions(): Promise<SessionListResponse> {
    return this.request("/v1/auth/sessions", { method: "GET" });
  }

  revokeSession(sessionId: string): Promise<{ revoked: boolean }> {
    return this.request(`/v1/auth/sessions/${encodeURIComponent(sessionId)}`, {
      method: "DELETE",
    });
  }

  async reauth(body: ReauthRequest): Promise<ReauthResponse> {
    const res = await this.request<ReauthResponse>("/v1/auth/reauth", {
      method: "POST",
      body,
      allowReauthRetry: false,
    });
    this.csrfToken = res.csrf_token;
    this.reauthToken = res.reauth_token;
    return res;
  }

  // --- Key Vault Gateway (Write-Only) ---

  listKeys(): Promise<KeyListResponse> {
    return this.request("/v1/keys", { method: "GET" });
  }

  storeKey(body: StoreKeyRequest): Promise<KeyMetadata> {
    return this.request("/v1/keys", {
      method: "POST",
      body,
      includeReauth: true,
    });
  }

  replaceKey(keyId: string, body: ReplaceKeyRequest): Promise<KeyMetadata> {
    return this.request(`/v1/keys/${encodeURIComponent(keyId)}`, {
      method: "PUT",
      body,
      includeReauth: true,
    });
  }

  deleteKey(keyId: string): Promise<DeleteKeyResponse> {
    return this.request(`/v1/keys/${encodeURIComponent(keyId)}`, {
      method: "DELETE",
      includeReauth: true,
    });
  }

  shredAllKeys(body: ShredAllRequest): Promise<ShredAllResponse> {
    return this.request("/v1/keys", {
      method: "DELETE",
      body,
      includeReauth: true,
    });
  }

  testKey(keyId: string): Promise<KeyTestResponse> {
    return this.request(`/v1/keys/${encodeURIComponent(keyId)}/test`, {
      method: "POST",
    });
  }

  // --- Persistent Folders, Threads, Search & Branching ---

  listFolders(): Promise<ChatFolderListResponse> {
    return this.request("/v1/folders", { method: "GET" });
  }

  createFolder(body: ChatFolderCreateRequest): Promise<ChatFolder> {
    return this.request("/v1/folders", { method: "POST", body });
  }

  updateFolder(
    folderId: string,
    body: ChatFolderUpdateRequest
  ): Promise<ChatFolder> {
    return this.request(`/v1/folders/${encodeURIComponent(folderId)}`, {
      method: "PATCH",
      body,
    });
  }

  deleteFolder(
    folderId: string
  ): Promise<{ folder_id: string; deleted: boolean }> {
    return this.request(`/v1/folders/${encodeURIComponent(folderId)}`, {
      method: "DELETE",
    });
  }

  listThreads(params?: {
    folder_id?: string | null;
    q?: string;
    include_archived?: boolean;
    limit?: number;
    offset?: number;
  }): Promise<ChatThreadListResponse> {
    const qs = new URLSearchParams();
    if (params?.folder_id) {
      qs.set("folder_id", params.folder_id);
    }
    if (params?.q && params.q.trim()) {
      qs.set("q", params.q.trim());
    }
    if (params?.include_archived !== undefined) {
      qs.set("include_archived", String(params.include_archived));
    }
    if (params?.limit !== undefined) {
      qs.set("limit", String(params.limit));
    }
    if (params?.offset !== undefined) {
      qs.set("offset", String(params.offset));
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return this.request(`/v1/threads${suffix}`, { method: "GET" });
  }

  createThread(body: ChatThreadCreateRequest = {}): Promise<ChatThread> {
    return this.request("/v1/threads", { method: "POST", body });
  }

  getThread(threadId: string): Promise<ChatThreadDetailResponse> {
    return this.request(`/v1/threads/${encodeURIComponent(threadId)}`, {
      method: "GET",
    });
  }

  updateThread(
    threadId: string,
    body: ChatThreadUpdateRequest
  ): Promise<ChatThread> {
    return this.request(`/v1/threads/${encodeURIComponent(threadId)}`, {
      method: "PATCH",
      body,
    });
  }

  deleteThread(
    threadId: string
  ): Promise<{ thread_id: string; deleted: boolean }> {
    return this.request(`/v1/threads/${encodeURIComponent(threadId)}`, {
      method: "DELETE",
    });
  }

  branchMessage(
    threadId: string,
    messageId: string,
    body: ChatMessageBranchRequest
  ): Promise<ChatMessageRecord> {
    return this.request(
      `/v1/threads/${encodeURIComponent(threadId)}/messages/${encodeURIComponent(messageId)}/branch`,
      {
        method: "POST",
        body,
      }
    );
  }

  // --- Model Catalog & Streaming Chat Gateway ---

  listModels(): Promise<ModelCatalogResponse> {
    return this.request("/v1/models", { method: "GET" });
  }

  async streamChatCompletion(
    body: ChatCompletionRequest,
    callbacks: SseStreamCallbacks,
    options?: { signal?: AbortSignal }
  ): Promise<void> {
    const headers: Record<string, string> = {
      Accept: "text/event-stream",
      "Content-Type": "application/json",
    };
    const csrf = this.getCsrfToken();
    if (csrf) {
      headers["X-CSRF-Token"] = csrf;
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}/v1/chat/completions`, {
        method: "POST",
        headers,
        credentials: "include",
        body: JSON.stringify({ ...body, stream: true }),
        signal: options?.signal,
      });
    } catch (err) {
      if (options?.signal?.aborted || (err instanceof Error && err.name === "AbortError")) {
        return;
      }
      throw new ApiError({
        status: 0,
        code: "NETWORK_ERROR",
        message: "Unable to reach the VELQORA gateway. Check your connection and retry.",
      });
    }

    if (!response.ok) {
      const retryHeader = response.headers.get("retry-after");
      const retryAfter = retryHeader ? Number.parseInt(retryHeader, 10) : null;
      let errBody: ApiErrorBody = {};
      if ((response.headers.get("content-type") ?? "").includes("application/json")) {
        try {
          errBody = (await response.json()) as ApiErrorBody;
        } catch {
          errBody = {};
        }
      }
      throw new ApiError({
        status: response.status,
        code: errBody.error?.code ?? `HTTP_${response.status}`,
        message:
          errBody.error?.message ??
          errBody.detail ??
          "Chat request could not be completed.",
        retryAfter: Number.isNaN(retryAfter) ? null : retryAfter,
        missingCapabilities: errBody.error?.missing_capabilities ?? [],
        compatibleModels: errBody.error?.compatible_models ?? [],
        autoModeAvailable: errBody.error?.auto_mode_available ?? false,
      });
    }

    if (!response.body) {
      callbacks.onDone?.();
      return;
    }

    let metaReceived = false;
    await parseSseStream(
      response.body,
      {
        onMeta: (meta) => {
          metaReceived = true;
          callbacks.onMeta?.(meta);
        },
        onDelta: callbacks.onDelta,
        onStreamError: callbacks.onStreamError,
        onDone: () => {
          if (!metaReceived) {
            const headerProvider = response.headers.get("x-velqora-provider");
            const headerModel = response.headers.get("x-velqora-model");
            const headerFailovers = Number.parseInt(
              response.headers.get("x-velqora-failover-count") ?? "0",
              10
            );
            if (headerProvider && headerModel) {
              callbacks.onMeta?.({
                provider_id: headerProvider,
                model_id: headerModel,
                tier: "tier_1",
                agent_mode: body.agent_mode ?? "general",
                failover_count: Number.isNaN(headerFailovers) ? 0 : headerFailovers,
                recovered_midstream: false,
                failover_events: [],
              });
            }
          }
          callbacks.onDone?.();
        },
      },
      options?.signal
    );
  }
}

export const apiClient = new VelqoraApiClient();
