"use client";

import * as React from "react";
import { ShieldAlert, UserX } from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  accountPrivacyClient,
  type AccountPrivacyClient,
  type AdminUserStatusResponse,
  type KillSwitchStateResponse,
} from "@/lib/account-privacy";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";

const KNOWN_PROVIDER_IDS = [
  "google-ai-studio",
  "groq",
  "openrouter",
  "cloudflare",
  "zai",
  "nvidia-nim",
  "anthropic",
  "openai",
] as const;

export function AdminControlsPanel({
  client = accountPrivacyClient,
}: {
  client?: AccountPrivacyClient;
}) {
  const [killSwitch, setKillSwitch] = React.useState<KillSwitchStateResponse | null>(null);
  const [loading, setLoading] = React.useState(true);
  const [denied, setDenied] = React.useState(false);
  const [loadError, setLoadError] = React.useState(false);

  const [globalDisabled, setGlobalDisabled] = React.useState(false);
  const [selectedProviders, setSelectedProviders] = React.useState<string[]>([]);
  const [extraProviders, setExtraProviders] = React.useState("");
  const [ksReason, setKsReason] = React.useState("");
  const [savingKs, setSavingKs] = React.useState(false);

  const [targetUserId, setTargetUserId] = React.useState("");
  const [suspendReason, setSuspendReason] = React.useState("");
  const [savingUser, setSavingUser] = React.useState(false);
  const [userActionResult, setUserActionResult] = React.useState<AdminUserStatusResponse | null>(
    null
  );

  const [statusMessage, setStatusMessage] = React.useState("");
  const [actionError, setActionError] = React.useState("");

  const applyKillSwitchState = React.useCallback((state: KillSwitchStateResponse) => {
    setKillSwitch(state);
    setGlobalDisabled(state.global_decrypt_disabled);
    const knownSet = new Set<string>(KNOWN_PROVIDER_IDS);
    setSelectedProviders(state.disabled_providers.filter((p) => knownSet.has(p)));
    const unknown = state.disabled_providers.filter((p) => !knownSet.has(p));
    setExtraProviders(unknown.join(", "));
  }, []);

  const loadState = React.useCallback(async () => {
    setLoading(true);
    setDenied(false);
    setLoadError(false);
    try {
      const state = await client.getKillSwitch();
      applyKillSwitchState(state);
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setDenied(true);
      } else {
        setLoadError(true);
      }
    } finally {
      setLoading(false);
    }
  }, [applyKillSwitchState, client]);

  React.useEffect(() => {
    void loadState();
  }, [loadState]);

  if (denied) {
    return (
      <Card role="status">
        <CardHeader>
          <CardTitle>Admin access restricted</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-zinc-700 dark:text-zinc-300">
            This console is available to authorized operations administrators only.
          </p>
        </CardContent>
      </Card>
    );
  }

  if (loadError) {
    return (
      <div role="alert" className="space-y-3 rounded-lg border border-red-300 p-4">
        <p className="text-sm font-medium text-red-900 dark:text-red-200">
          Admin controls could not be loaded. Please retry.
        </p>
        <Button type="button" variant="outline" size="sm" onClick={() => void loadState()}>
          Retry
        </Button>
      </div>
    );
  }

  if (loading || !killSwitch) {
    return (
      <p role="status" className="text-sm text-zinc-700 dark:text-zinc-300">
        Loading admin controls…
      </p>
    );
  }

  const toggleProvider = (providerId: string) => {
    setSelectedProviders((prev) =>
      prev.includes(providerId)
        ? prev.filter((item) => item !== providerId)
        : [...prev, providerId]
    );
  };

  const handleSaveKillSwitch = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!ksReason.trim()) return;
    setSavingKs(true);
    setActionError("");
    setStatusMessage("");

    const customList = extraProviders
      .split(",")
      .map((item) => item.trim())
      .filter(Boolean);
    const mergedProviders = Array.from(new Set([...selectedProviders, ...customList]));

    try {
      const updated = await client.updateKillSwitch({
        global_decrypt_disabled: globalDisabled,
        disabled_providers: mergedProviders,
        reason: ksReason.trim(),
      });
      applyKillSwitchState(updated);
      setStatusMessage(
        updated.global_decrypt_disabled
          ? "Emergency global Key-Broker kill switch activated."
          : updated.disabled_providers.length > 0
            ? `Per-provider kill switch updated (${updated.disabled_providers.join(", ")}).`
            : "Key-Broker kill switch cleared; all providers operational."
      );
    } catch (err) {
      setActionError(
        err instanceof ApiError
          ? err.message
          : "Failed to update Key-Broker kill switch."
      );
    } finally {
      setSavingKs(false);
    }
  };

  const handleUserSuspension = async (suspend: boolean) => {
    if (!targetUserId.trim() || !suspendReason.trim()) return;
    setSavingUser(true);
    setActionError("");
    setStatusMessage("");
    try {
      const result = suspend
        ? await client.suspendUser(targetUserId.trim(), suspendReason.trim())
        : await client.unsuspendUser(targetUserId.trim(), suspendReason.trim());
      setUserActionResult(result);
      setStatusMessage(
        result.suspended
          ? `Account ${result.user_id} suspended immediately.`
          : `Account ${result.user_id} restored to active status.`
      );
    } catch (err) {
      setActionError(
        err instanceof ApiError ? err.message : "Failed to update user account status."
      );
    } finally {
      setSavingUser(false);
    }
  };

  return (
    <div className="space-y-6">
      <header>
        <p className="text-sm font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">
          Operations &amp; Incident Containment
        </p>
        <h1 className="mt-1 text-3xl font-bold text-zinc-950 dark:text-zinc-50">
          Admin Controls &amp; Kill Switch
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-zinc-700 dark:text-zinc-300">
          Immediately halt Zone 4 Key-Broker decryption operations globally or per
          provider, and suspend or restore abusive user accounts.
        </p>
      </header>

      <div role="status" aria-live="polite">
        {statusMessage && (
          <p className="rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-100">
            {statusMessage}
          </p>
        )}
      </div>

      {actionError && (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm font-medium text-red-950 dark:border-red-800 dark:bg-red-950/60 dark:text-red-100"
        >
          {actionError}
        </div>
      )}

      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <CardTitle className="flex items-center gap-2 text-lg">
              <ShieldAlert className="h-5 w-5 text-red-700 dark:text-red-400" aria-hidden="true" />
              <span>Key-Broker Emergency Kill Switch</span>
            </CardTitle>
            <span
              className={
                killSwitch.global_decrypt_disabled
                  ? "rounded-full bg-red-700 px-3 py-1 text-xs font-semibold text-white dark:bg-red-600"
                  : "rounded-full bg-emerald-700 px-3 py-1 text-xs font-semibold text-white dark:bg-emerald-600"
              }
            >
              {killSwitch.global_decrypt_disabled
                ? "Global Decrypts Halted"
                : "Vault Decrypts Operational"}
            </span>
          </div>
          <CardDescription>
            Last updated: {new Date(killSwitch.updated_at).toLocaleString()} · Reason:{" "}
            {killSwitch.reason || "None recorded"}
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSaveKillSwitch} className="space-y-4">
            <label className="flex items-center gap-2.5 text-sm font-medium text-zinc-900 dark:text-zinc-100">
              <input
                type="checkbox"
                checked={globalDisabled}
                onChange={(e) => setGlobalDisabled(e.target.checked)}
                className="h-4 w-4 rounded border-zinc-300 accent-red-700"
              />
              <span>Disable ALL Key-Broker decrypt operations globally</span>
            </label>

            <fieldset className="space-y-2">
              <legend className="text-xs font-semibold uppercase tracking-wide text-zinc-700 dark:text-zinc-300">
                Disabled providers (per-provider halt)
              </legend>
              <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {KNOWN_PROVIDER_IDS.map((providerId) => (
                  <label
                    key={providerId}
                    className="flex items-center gap-2 rounded-md border border-zinc-200 px-3 py-2 text-xs font-medium text-zinc-800 dark:border-zinc-800 dark:text-zinc-200"
                  >
                    <input
                      type="checkbox"
                      checked={selectedProviders.includes(providerId)}
                      onChange={() => toggleProvider(providerId)}
                      className="h-4 w-4 rounded border-zinc-300 accent-emerald-700"
                    />
                    <span>{providerId}</span>
                  </label>
                ))}
              </div>
            </fieldset>

            <div className="space-y-1.5">
              <label
                htmlFor="extra-disabled-providers"
                className="block text-xs font-semibold uppercase tracking-wide text-zinc-700 dark:text-zinc-300"
              >
                Additional disabled providers (comma-separated)
              </label>
              <Input
                id="extra-disabled-providers"
                value={extraProviders}
                onChange={(e) => setExtraProviders(e.target.value)}
                placeholder="e.g. deepseek-official, cohere"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="kill-switch-reason"
                className="block text-xs font-semibold uppercase tracking-wide text-zinc-700 dark:text-zinc-300"
              >
                Kill-switch audit reason
              </label>
              <Input
                id="kill-switch-reason"
                value={ksReason}
                onChange={(e) => setKsReason(e.target.value)}
                placeholder="e.g. SEV-1 decrypt spike triage or upstream key compromise"
                required
              />
            </div>

            <Button type="submit" disabled={!ksReason.trim() || savingKs}>
              {savingKs ? "Saving Kill Switch..." : "Save Kill Switch"}
            </Button>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-lg">
            <UserX className="h-5 w-5 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
            <span>User Account Suspension</span>
          </CardTitle>
          <CardDescription>
            Immediately blocks authenticated sessions and{" "}
            <code className="font-mono text-xs">uah_...</code> developer virtual keys with{" "}
            <code className="font-mono text-xs">403 account_suspended</code>.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label
                htmlFor="suspend-user-id"
                className="block text-xs font-semibold uppercase tracking-wide text-zinc-700 dark:text-zinc-300"
              >
                Target User ID (UUID)
              </label>
              <Input
                id="suspend-user-id"
                value={targetUserId}
                onChange={(e) => setTargetUserId(e.target.value)}
                placeholder="00000000-0000-4000-8000-000000000000"
              />
            </div>
            <div className="space-y-1.5">
              <label
                htmlFor="suspend-reason"
                className="block text-xs font-semibold uppercase tracking-wide text-zinc-700 dark:text-zinc-300"
              >
                Suspension audit reason
              </label>
              <Input
                id="suspend-reason"
                value={suspendReason}
                onChange={(e) => setSuspendReason(e.target.value)}
                placeholder="e.g. Automated scraping abuse detected"
              />
            </div>
          </div>

          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              variant="destructive"
              disabled={!targetUserId.trim() || !suspendReason.trim() || savingUser}
              onClick={() => void handleUserSuspension(true)}
            >
              Suspend Account
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={!targetUserId.trim() || !suspendReason.trim() || savingUser}
              onClick={() => void handleUserSuspension(false)}
            >
              Unsuspend Account
            </Button>
          </div>

          {userActionResult && (
            <div className="rounded-md border border-zinc-200 bg-zinc-50 p-3 text-xs text-zinc-800 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-200">
              <p>
                <strong>User:</strong> {userActionResult.user_id} ·{" "}
                <strong>Status:</strong>{" "}
                {userActionResult.suspended ? "Suspended" : "Active"}
              </p>
              <p>
                <strong>Reason:</strong> {userActionResult.reason}
              </p>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
