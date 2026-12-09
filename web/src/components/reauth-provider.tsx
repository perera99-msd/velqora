"use client";

import * as React from "react";
import { ShieldAlert } from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import type { ReauthMethod } from "@/lib/api/types";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

interface PendingReauth {
  resolve: (token: string | null) => void;
}

interface ReauthContextValue {
  requestReauth: () => Promise<string | null>;
  statusAnnouncement: string;
}

const ReauthContext = React.createContext<ReauthContextValue>({
  requestReauth: async () => null,
  statusAnnouncement: "",
});

export function useReauth(): ReauthContextValue {
  return React.useContext(ReauthContext);
}

export function ReauthProvider({
  children,
  client = apiClient,
}: {
  children: React.ReactNode;
  client?: VelqoraApiClient;
}) {
  const [open, setOpen] = React.useState(false);
  const [method, setMethod] = React.useState<ReauthMethod>("password");
  const [assertion, setAssertion] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);
  const [errorMessage, setErrorMessage] = React.useState<string | null>(null);
  const [statusAnnouncement, setStatusAnnouncement] = React.useState("");
  const pendingRef = React.useRef<PendingReauth | null>(null);

  const requestReauth = React.useCallback((): Promise<string | null> => {
    setErrorMessage(null);
    setAssertion("");
    setMethod("password");
    setOpen(true);
    return new Promise<string | null>((resolve) => {
      pendingRef.current = { resolve };
    });
  }, []);

  React.useEffect(() => {
    client.setReauthHandler(requestReauth);
    return () => {
      client.setReauthHandler(null);
    };
  }, [client, requestReauth]);

  const handleClose = (nextOpen: boolean) => {
    if (!nextOpen) {
      setOpen(false);
      setAssertion("");
      setErrorMessage(null);
      if (pendingRef.current) {
        pendingRef.current.resolve(null);
        pendingRef.current = null;
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setErrorMessage(null);
    try {
      let challengeId: string | undefined;
      let credential: Record<string, unknown> | undefined;

      if (method === "passkey") {
        const opts = await client.passkeyAuthenticateOptions({});
        challengeId = opts.challenge_id;
        credential = {
          assertion_token: assertion.trim() || "passkey-assertion",
        };
      }

      const res = await client.reauth({
        method,
        assertion: method === "passkey" ? assertion.trim() || "passkey" : assertion,
        challenge_id: challengeId,
        credential,
      });

      setStatusAnnouncement(
        "Identity confirmed. Retrying your protected action."
      );
      setOpen(false);
      setAssertion("");
      if (pendingRef.current) {
        pendingRef.current.resolve(res.reauth_token);
        pendingRef.current = null;
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Verification failed. Please try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <ReauthContext.Provider value={{ requestReauth, statusAnnouncement }}>
      {children}
      <div
        role="status"
        aria-live="polite"
        className="sr-only"
        data-testid="reauth-live-status"
      >
        {statusAnnouncement}
      </div>
      <Dialog open={open} onOpenChange={handleClose}>
        <DialogContent aria-describedby="reauth-modal-desc">
          <div className="flex items-center gap-2">
            <ShieldAlert
              className="h-5 w-5 text-amber-600 dark:text-amber-400"
              aria-hidden="true"
            />
            <DialogTitle>Confirm your identity</DialogTitle>
          </div>
          <DialogDescription id="reauth-modal-desc">
            Step-up verification is required before creating, modifying, or
            deleting protected credentials. Once verified, your action will retry
            automatically.
          </DialogDescription>

          <div
            role="tablist"
            aria-label="Re-authentication method"
            className="mt-4 grid grid-cols-3 gap-2"
          >
            {(["password", "totp", "passkey"] as const).map((tab) => (
              <Button
                key={tab}
                role="tab"
                aria-selected={method === tab}
                variant={method === tab ? "primary" : "outline"}
                size="sm"
                onClick={() => {
                  setMethod(tab);
                  setAssertion("");
                  setErrorMessage(null);
                }}
              >
                {tab === "password"
                  ? "Password"
                  : tab === "totp"
                    ? "TOTP Code"
                    : "Passkey"}
              </Button>
            ))}
          </div>

          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            <div>
              <label
                htmlFor="reauth-assertion-input"
                className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
              >
                {method === "password"
                  ? "Current password"
                  : method === "totp"
                    ? "6-digit authenticator code"
                    : "Passkey assertion confirmation"}
              </label>
              <Input
                id="reauth-assertion-input"
                type={method === "password" ? "password" : "text"}
                autoComplete="off"
                required={method !== "passkey"}
                value={assertion}
                onChange={(e) => setAssertion(e.target.value)}
                placeholder={
                  method === "password"
                    ? "Enter your password"
                    : method === "totp"
                      ? "123456"
                      : "Press Verify to use your passkey"
                }
                className="mt-1.5"
              />
            </div>

            {errorMessage ? (
              <p
                role="alert"
                aria-live="assertive"
                className="rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
              >
                {errorMessage}
              </p>
            ) : null}

            <div className="flex justify-end gap-2">
              <Button
                variant="outline"
                onClick={() => handleClose(false)}
                disabled={submitting}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={submitting}>
                {submitting ? "Verifying..." : "Verify & Continue"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </ReauthContext.Provider>
  );
}
