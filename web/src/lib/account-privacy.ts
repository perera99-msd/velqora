/**
 * OpenAPI-aligned Account Privacy, GDPR Export, Crypto-Shred Deletion & Admin Controls client (Sprint 7).
 *
 * Security invariants:
 * - Uses `credentials: "include"` for httpOnly/__Host- session cookies.
 * - Keeps CSRF and step-up re-auth grants strictly in process memory.
 * - Never writes API keys, virtual keys, or auth tokens to browser storage.
 */

import { apiClient, type ReauthPromptHandler, type VelqoraApiClient } from "./api/client";

export interface AccountExportResult {
  blob: Blob;
  filename: string;
}

export interface AccountDeleteRequest {
  confirm_phrase: string;
}

export interface AccountDeleteResponse {
  deleted: true;
  shredded_keys_count: number;
  purged_r2_objects: number;
  revoked_sessions: number;
  audit_event: "crypto_shred_account";
}

export interface AdminUserSuspensionRequest {
  reason: string;
}

export interface AdminUserStatusResponse {
  user_id: string;
  is_active: boolean;
  suspended: boolean;
  revoked_sessions?: number;
  reason: string;
  updated_at: string;
}

export interface KillSwitchUpdateRequest {
  global_decrypt_disabled: boolean;
  disabled_providers: string[];
  reason: string;
}

export interface KillSwitchStateResponse {
  global_decrypt_disabled: boolean;
  disabled_providers: string[];
  reason: string;
  updated_at: string;
}

export class AccountPrivacyClient {
  private readonly api: VelqoraApiClient;

  constructor(api?: VelqoraApiClient) {
    this.api = api ?? apiClient;
  }

  setReauthHandler(handler: ReauthPromptHandler): void {
    this.api.setReauthHandler(handler);
  }

  // --- GDPR & Account Privacy ---

  async exportAccountData(): Promise<AccountExportResult> {
    return this.api.requestBlob("/v1/account/export", {
      method: "POST",
      includeReauth: true,
    });
  }

  async deleteAccount(confirmPhrase: string): Promise<AccountDeleteResponse> {
    const body: AccountDeleteRequest = { confirm_phrase: confirmPhrase };
    const response = await this.api.request<AccountDeleteResponse>("/v1/account/delete", {
      method: "POST",
      body,
      includeReauth: true,
    });
    this.api.clearVolatileTokens();
    return response;
  }

  // --- Admin Controls & Key-Broker Kill Switch ---

  async getKillSwitch(): Promise<KillSwitchStateResponse> {
    return this.api.request<KillSwitchStateResponse>("/v1/admin/kill-switch", {
      method: "GET",
    });
  }

  async updateKillSwitch(body: KillSwitchUpdateRequest): Promise<KillSwitchStateResponse> {
    return this.api.request<KillSwitchStateResponse>("/v1/admin/kill-switch", {
      method: "POST",
      body,
    });
  }

  async suspendUser(userId: string, reason: string): Promise<AdminUserStatusResponse> {
    const body: AdminUserSuspensionRequest = { reason };
    return this.api.request<AdminUserStatusResponse>(
      `/v1/admin/users/${encodeURIComponent(userId)}/suspend`,
      {
        method: "POST",
        body,
      }
    );
  }

  async unsuspendUser(userId: string, reason: string): Promise<AdminUserStatusResponse> {
    const body: AdminUserSuspensionRequest = { reason };
    return this.api.request<AdminUserStatusResponse>(
      `/v1/admin/users/${encodeURIComponent(userId)}/unsuspend`,
      {
        method: "POST",
        body,
      }
    );
  }
}

export const accountPrivacyClient = new AccountPrivacyClient();

export const exportAccountData = () => accountPrivacyClient.exportAccountData();
export const deleteAccount = (confirmPhrase: string) =>
  accountPrivacyClient.deleteAccount(confirmPhrase);
export const getKillSwitch = () => accountPrivacyClient.getKillSwitch();
export const updateKillSwitch = (body: KillSwitchUpdateRequest) =>
  accountPrivacyClient.updateKillSwitch(body);
export const suspendUser = (userId: string, reason: string) =>
  accountPrivacyClient.suspendUser(userId, reason);
export const unsuspendUser = (userId: string, reason: string) =>
  accountPrivacyClient.unsuspendUser(userId, reason);
