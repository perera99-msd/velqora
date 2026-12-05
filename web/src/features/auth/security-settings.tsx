"use client";

import * as React from "react";
import { Fingerprint, Laptop, ShieldCheck, Trash2 } from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { PasskeySummary, SessionSummary } from "@/lib/api/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";

export function SecuritySettingsPanel({
  client = apiClient,
}: {
  client?: VelqoraApiClient;
}) {
  // TOTP state
  const [totpUri, setTotpUri] = React.useState<string | null>(null);
  const [totpCode, setTotpCode] = React.useState("");
  const [disableCode, setDisableCode] = React.useState("");
  const [totpEnabled, setTotpEnabled] = React.useState(false);
  const [totpStatus, setTotpStatus] = React.useState<string | null>(null);
  const [totpError, setTotpError] = React.useState<string | null>(null);

  // Passkey state
  const [passkeyLabel, setPasskeyLabel] = React.useState("Workstation Passkey");
  const [passkeys, setPasskeys] = React.useState<PasskeySummary[]>([]);
  const [passkeyStatus, setPasskeyStatus] = React.useState<string | null>(null);
  const [passkeyError, setPasskeyError] = React.useState<string | null>(null);

  // Sessions state
  const [sessions, setSessions] = React.useState<SessionSummary[]>([]);
  const [sessionsLoading, setSessionsLoading] = React.useState(true);
  const [sessionsError, setSessionsError] = React.useState<string | null>(null);
  const [sessionStatus, setSessionStatus] = React.useState<string | null>(null);

  const loadSessions = React.useCallback(async () => {
    setSessionsLoading(true);
    setSessionsError(null);
    try {
      const res = await client.listSessions();
      setSessions(res.sessions);
    } catch (err) {
      setSessionsError(
        err instanceof ApiError
          ? err.message
          : "Sign in to view and manage active sessions."
      );
    } finally {
      setSessionsLoading(false);
    }
  }, [client]);

  React.useEffect(() => {
    void loadSessions();
  }, [loadSessions]);

  const handleEnrollTotp = async () => {
    setTotpError(null);
    setTotpStatus(null);
    try {
      const res = await client.enrollTotp();
      setTotpUri(res.provisioning_uri);
      setTotpStatus(
        "Authenticator URI generated. Enter a 6-digit code below to activate TOTP MFA."
      );
    } catch (err) {
      setTotpError(
        err instanceof ApiError ? err.message : "Failed to start TOTP setup."
      );
    }
  };

  const handleVerifyTotp = async (e: React.FormEvent) => {
    e.preventDefault();
    setTotpError(null);
    setTotpStatus(null);
    try {
      const res = await client.verifyTotp({ code: totpCode.trim() });
      setTotpEnabled(res.mfa_enabled);
      setTotpCode("");
      setTotpUri(null);
      setTotpStatus("TOTP MFA enabled and session rotated.");
    } catch (err) {
      setTotpError(
        err instanceof ApiError ? err.message : "Invalid TOTP verification code."
      );
    }
  };

  const handleDisableTotp = async (e: React.FormEvent) => {
    e.preventDefault();
    setTotpError(null);
    setTotpStatus(null);
    try {
      await client.disableTotp({ code: disableCode.trim() });
      setTotpEnabled(false);
      setDisableCode("");
      setTotpStatus("TOTP MFA disabled.");
    } catch (err) {
      setTotpError(
        err instanceof ApiError ? err.message : "Could not disable TOTP MFA."
      );
    }
  };

  const handleRegisterPasskey = async () => {
    setPasskeyError(null);
    setPasskeyStatus(null);
    try {
      const opts = await client.passkeyRegisterOptions();
      const created = await client.passkeyRegisterVerify({
        challenge_id: opts.challenge_id,
        label: passkeyLabel.trim() || "Passkey",
        credential: { attestation_type: "webauthn" },
      });
      setPasskeys((prev) => [created, ...prev]);
      setPasskeyStatus(`Passkey "${created.label}" registered.`);
    } catch (err) {
      setPasskeyError(
        err instanceof ApiError
          ? err.message
          : "Passkey registration could not be completed."
      );
    }
  };

  const handleDeletePasskey = async (passkeyId: string) => {
    setPasskeyError(null);
    try {
      await client.deletePasskey(passkeyId);
      setPasskeys((prev) => prev.filter((p) => p.passkey_id !== passkeyId));
      setPasskeyStatus("Passkey removed.");
    } catch (err) {
      setPasskeyError(
        err instanceof ApiError ? err.message : "Failed to remove passkey."
      );
    }
  };

  const handleRevokeSession = async (sessionId: string) => {
    setSessionStatus(null);
    try {
      await client.revokeSession(sessionId);
      setSessions((prev) => prev.filter((s) => s.session_id !== sessionId));
      setSessionStatus("Session revoked.");
    } catch (err) {
      setSessionsError(
        err instanceof ApiError ? err.message : "Unable to revoke session."
      );
    }
  };

  const handleLogoutAll = async () => {
    setSessionStatus(null);
    try {
      await client.logoutAll();
      setSessions([]);
      setSessionStatus("Signed out of all active sessions.");
    } catch (err) {
      setSessionsError(
        err instanceof ApiError ? err.message : "Unable to revoke all sessions."
      );
    }
  };

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold tracking-tight text-zinc-950 dark:text-zinc-50">
          Account Security &amp; Sessions
        </h1>
        <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-300">
          Manage TOTP authenticator MFA, hardware passkeys, and active opaque
          sessions.
        </p>
      </header>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* TOTP MFA */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <ShieldCheck
                  className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                  aria-hidden="true"
                />
                <CardTitle>TOTP Authenticator MFA</CardTitle>
              </div>
              <Badge variant={totpEnabled ? "success" : "default"}>
                {totpEnabled ? "Enabled" : "Not enabled"}
              </Badge>
            </div>
            <CardDescription>
              TOTP secrets are AES-256-GCM encrypted at rest and never stored in
              plaintext.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <Button variant="outline" onClick={handleEnrollTotp}>
              Enroll TOTP authenticator
            </Button>

            {totpUri ? (
              <div className="rounded-md border border-zinc-300 bg-zinc-50 p-3 text-xs dark:border-zinc-700 dark:bg-zinc-950">
                <p className="font-semibold text-zinc-900 dark:text-zinc-100">
                  Provisioning URI (add to your authenticator app):
                </p>
                <code
                  data-testid="totp-provisioning-uri"
                  className="mt-1 block break-all text-zinc-800 dark:text-zinc-200"
                >
                  {totpUri}
                </code>
              </div>
            ) : null}

            <form onSubmit={handleVerifyTotp} className="flex flex-wrap gap-2">
              <label htmlFor="totp-verify-code" className="sr-only">
                6-digit TOTP verification code
              </label>
              <Input
                id="totp-verify-code"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                required
                value={totpCode}
                onChange={(e) => setTotpCode(e.target.value)}
                placeholder="Enter 6-digit code to verify"
                className="flex-1"
              />
              <Button type="submit">Verify TOTP</Button>
            </form>

            {totpEnabled ? (
              <form
                onSubmit={handleDisableTotp}
                className="flex flex-wrap gap-2 border-t border-zinc-200 pt-3 dark:border-zinc-800"
              >
                <label htmlFor="totp-disable-code" className="sr-only">
                  TOTP code to disable MFA
                </label>
                <Input
                  id="totp-disable-code"
                  type="text"
                  inputMode="numeric"
                  required
                  value={disableCode}
                  onChange={(e) => setDisableCode(e.target.value)}
                  placeholder="6-digit code to disable"
                  className="flex-1"
                />
                <Button type="submit" variant="destructive">
                  Disable TOTP
                </Button>
              </form>
            ) : null}

            {totpError ? (
              <p role="alert" aria-live="assertive" className="text-xs text-red-700 dark:text-red-300">
                {totpError}
              </p>
            ) : null}
            {totpStatus ? (
              <p role="status" aria-live="polite" className="text-xs text-emerald-800 dark:text-emerald-300">
                {totpStatus}
              </p>
            ) : null}
          </CardContent>
        </Card>

        {/* Passkeys */}
        <Card>
          <CardHeader>
            <div className="flex items-center gap-2">
              <Fingerprint
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Passkeys (WebAuthn)</CardTitle>
            </div>
            <CardDescription>
              Register phishing-resistant passkeys for passwordless sign-in and
              step-up re-authentication.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="flex flex-wrap gap-2">
              <label htmlFor="passkey-label" className="sr-only">
                Passkey label
              </label>
              <Input
                id="passkey-label"
                value={passkeyLabel}
                onChange={(e) => setPasskeyLabel(e.target.value)}
                placeholder="Passkey name"
                className="flex-1"
              />
              <Button onClick={handleRegisterPasskey}>Register passkey</Button>
            </div>

            {passkeys.length === 0 ? (
              <p className="text-xs text-zinc-600 dark:text-zinc-300">
                No passkeys registered in this view yet.
              </p>
            ) : (
              <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
                {passkeys.map((pk) => (
                  <li
                    key={pk.passkey_id}
                    className="flex items-center justify-between py-2 text-sm"
                  >
                    <div>
                      <p className="font-medium">{pk.label}</p>
                      <p className="text-xs text-zinc-600 dark:text-zinc-400">
                        Added {pk.created_at}
                      </p>
                    </div>
                    <Button
                      variant="ghost"
                      size="icon"
                      onClick={() => void handleDeletePasskey(pk.passkey_id)}
                      aria-label={`Remove passkey ${pk.label}`}
                    >
                      <Trash2 className="h-4 w-4" aria-hidden="true" />
                    </Button>
                  </li>
                ))}
              </ul>
            )}

            {passkeyError ? (
              <p role="alert" aria-live="assertive" className="text-xs text-red-700 dark:text-red-300">
                {passkeyError}
              </p>
            ) : null}
            {passkeyStatus ? (
              <p role="status" aria-live="polite" className="text-xs text-emerald-800 dark:text-emerald-300">
                {passkeyStatus}
              </p>
            ) : null}
          </CardContent>
        </Card>
      </div>

      {/* Active Sessions */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Laptop
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Active Sessions</CardTitle>
            </div>
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => void loadSessions()}>
                Refresh
              </Button>
              <Button variant="destructive" size="sm" onClick={handleLogoutAll}>
                Sign out all devices
              </Button>
            </div>
          </div>
          <CardDescription>
            Server-side opaque sessions stored strictly as SHA-256 hashes.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {sessionsLoading ? (
            <p role="status" aria-live="polite" className="text-sm text-zinc-600 dark:text-zinc-300">
              Loading active sessions...
            </p>
          ) : sessionsError ? (
            <p role="alert" aria-live="assertive" className="text-sm text-red-700 dark:text-red-300">
              {sessionsError}
            </p>
          ) : sessions.length === 0 ? (
            <p className="text-sm text-zinc-600 dark:text-zinc-300">
              No active sessions found.
            </p>
          ) : (
            <ul className="divide-y divide-zinc-200 dark:divide-zinc-800">
              {sessions.map((s) => (
                <li
                  key={s.session_id}
                  className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm"
                >
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">
                        {s.user_agent || "Browser session"}
                      </span>
                      {s.is_current ? (
                        <Badge variant="success">Current</Badge>
                      ) : null}
                      {s.mfa_verified ? (
                        <Badge variant="default">MFA verified</Badge>
                      ) : null}
                    </div>
                    <p className="mt-0.5 text-xs text-zinc-600 dark:text-zinc-400">
                      IP {s.ip_address || "unknown"} • Last seen {s.last_seen_at}
                    </p>
                  </div>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void handleRevokeSession(s.session_id)}
                    aria-label={`Revoke session ${s.session_id}`}
                  >
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          )}

          {sessionStatus ? (
            <p
              role="status"
              aria-live="polite"
              className="mt-3 text-xs text-emerald-800 dark:text-emerald-300"
            >
              {sessionStatus}
            </p>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
