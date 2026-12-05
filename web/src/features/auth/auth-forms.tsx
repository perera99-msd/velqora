"use client";

import * as React from "react";
import Link from "next/link";
import { Fingerprint, KeyRound, MailCheck } from "lucide-react";
import { ApiError, apiClient, type VelqoraApiClient } from "@/lib/api/client";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { TurnstileWidget } from "@/components/turnstile-widget";

export function SignupForm({
  client = apiClient,
  onSuccess,
}: {
  client?: VelqoraApiClient;
  onSuccess?: () => void;
}) {
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [turnstileToken, setTurnstileToken] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);
  const [feedback, setFeedback] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!turnstileToken) {
      setError("Please complete the human verification check first.");
      return;
    }
    setSubmitting(true);
    setError(null);
    setFeedback(null);
    try {
      const res = await client.signup({
        email: email.trim(),
        password,
        turnstile_token: turnstileToken,
      });
      setPassword("");
      setFeedback(
        res.message ||
          "If eligible, a verification email has been sent. Please check your inbox."
      );
      onSuccess?.();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to complete sign up. Please try again."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card className="mx-auto max-w-md">
      <CardHeader>
        <CardTitle>Create your VELQORA account</CardTitle>
        <CardDescription>
          Zero-trust BYOK workspace with isolated KMS encryption and httpOnly
          sessions.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="signup-email"
              className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              Email address
            </label>
            <Input
              id="signup-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className="mt-1.5"
            />
          </div>

          <div>
            <label
              htmlFor="signup-password"
              className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              Password (minimum 12 characters)
            </label>
            <Input
              id="signup-password"
              type="password"
              autoComplete="new-password"
              minLength={12}
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Use a strong passphrase"
              className="mt-1.5"
            />
          </div>

          <TurnstileWidget
            idPrefix="signup-turnstile"
            token={turnstileToken}
            onToken={setTurnstileToken}
          />

          {error ? (
            <p
              role="alert"
              aria-live="assertive"
              className="rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              {error}
            </p>
          ) : null}

          {feedback ? (
            <p
              role="status"
              aria-live="polite"
              className="rounded-md border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
            >
              {feedback}
            </p>
          ) : null}

          <Button type="submit" className="w-full" disabled={submitting}>
            {submitting ? "Creating account..." : "Create account"}
          </Button>
        </form>
      </CardContent>
      <CardFooter className="justify-between text-xs text-zinc-600 dark:text-zinc-300">
        <Link href="/auth/login" className="underline hover:text-emerald-700 dark:hover:text-emerald-400">
          Already have an account? Sign in
        </Link>
        <Link href="/auth/verify-email" className="underline hover:text-emerald-700 dark:hover:text-emerald-400">
          Verify email
        </Link>
      </CardFooter>
    </Card>
  );
}

export function LoginForm({
  client = apiClient,
  onAuthenticated,
}: {
  client?: VelqoraApiClient;
  onAuthenticated?: (mfaRequired: boolean) => void;
}) {
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [totpCode, setTotpCode] = React.useState("");
  const [turnstileToken, setTurnstileToken] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);
  const [passkeyBusy, setPasskeyBusy] = React.useState(false);
  const [status, setStatus] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!turnstileToken) {
      setError("Please complete the human verification check first.");
      return;
    }
    setSubmitting(true);
    setError(null);
    setStatus(null);
    try {
      const res = await client.login({
        email: email.trim(),
        password,
        turnstile_token: turnstileToken,
        totp_code: totpCode.trim() || undefined,
      });
      setPassword("");
      setStatus(
        res.mfa_required
          ? "Signed in. Complete MFA verification to access your Key Vault."
          : "Signed in successfully."
      );
      onAuthenticated?.(res.mfa_required);
    } catch (err) {
      // Generic non-enumerating error copy (never reveal whether account exists)
      if (err instanceof ApiError && err.status === 429) {
        setError("Too many sign-in attempts. Please wait and try again.");
      } else {
        setError("Invalid credentials or verification failed.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handlePasskeySignIn = async () => {
    setPasskeyBusy(true);
    setError(null);
    setStatus(null);
    try {
      const opts = await client.passkeyAuthenticateOptions({
        email: email.trim() || undefined,
      });
      await client.passkeyAuthenticateVerify({
        challenge_id: opts.challenge_id,
        credential: { assertion_type: "webauthn" },
      });
      setStatus("Signed in with passkey.");
      onAuthenticated?.(false);
    } catch {
      setError("Passkey sign-in could not be completed. Please try again.");
    } finally {
      setPasskeyBusy(false);
    }
  };

  return (
    <Card className="mx-auto max-w-md">
      <CardHeader>
        <CardTitle>Sign in to VELQORA</CardTitle>
        <CardDescription>
          Sessions use httpOnly, Secure cookies and rotate automatically on sign
          in and MFA verification.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="login-email"
              className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              Email address
            </label>
            <Input
              id="login-email"
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="you@example.com"
              className="mt-1.5"
            />
          </div>

          <div>
            <label
              htmlFor="login-password"
              className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              Password
            </label>
            <Input
              id="login-password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1.5"
            />
          </div>

          <div>
            <label
              htmlFor="login-totp"
              className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              Authenticator code (optional, if MFA enabled)
            </label>
            <Input
              id="login-totp"
              type="text"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={totpCode}
              onChange={(e) => setTotpCode(e.target.value)}
              placeholder="6-digit TOTP code"
              className="mt-1.5"
            />
          </div>

          <TurnstileWidget
            idPrefix="login-turnstile"
            token={turnstileToken}
            onToken={setTurnstileToken}
          />

          {error ? (
            <p
              role="alert"
              aria-live="assertive"
              className="rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              {error}
            </p>
          ) : null}

          {status ? (
            <p
              role="status"
              aria-live="polite"
              className="rounded-md border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
            >
              {status}
            </p>
          ) : null}

          <Button type="submit" className="w-full" disabled={submitting}>
            {submitting ? "Signing in..." : "Sign in"}
          </Button>
        </form>

        <div className="mt-4 border-t border-zinc-200 pt-4 dark:border-zinc-800">
          <Button
            variant="outline"
            className="w-full"
            onClick={handlePasskeySignIn}
            disabled={passkeyBusy}
          >
            <Fingerprint className="h-4 w-4" aria-hidden="true" />
            {passkeyBusy ? "Checking passkey..." : "Sign in with a passkey"}
          </Button>
        </div>
      </CardContent>
      <CardFooter className="justify-between text-xs text-zinc-600 dark:text-zinc-300">
        <Link href="/auth/signup" className="underline hover:text-emerald-700 dark:hover:text-emerald-400">
          Create account
        </Link>
        <Link href="/auth/password-reset" className="underline hover:text-emerald-700 dark:hover:text-emerald-400">
          Reset password
        </Link>
      </CardFooter>
    </Card>
  );
}

export function VerifyEmailForm({
  client = apiClient,
}: {
  client?: VelqoraApiClient;
}) {
  const [token, setToken] = React.useState("");
  const [submitting, setSubmitting] = React.useState(false);
  const [status, setStatus] = React.useState<string | null>(null);
  const [error, setError] = React.useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    setStatus(null);
    try {
      await client.verifyEmail({ token: token.trim() });
      setStatus("Email verified. You can now sign in to your account.");
      setToken("");
    } catch {
      setError("Verification link or token is invalid or has expired.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card className="mx-auto max-w-md">
      <CardHeader>
        <div className="flex items-center gap-2">
          <MailCheck
            className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
            aria-hidden="true"
          />
          <CardTitle>Verify your email</CardTitle>
        </div>
        <CardDescription>
          Paste the single-use verification token sent to your email inbox.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              htmlFor="verify-email-token"
              className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
            >
              Verification token
            </label>
            <Input
              id="verify-email-token"
              type="text"
              autoComplete="off"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder="Paste verification token"
              className="mt-1.5"
            />
          </div>

          {error ? (
            <p
              role="alert"
              aria-live="assertive"
              className="rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              {error}
            </p>
          ) : null}

          {status ? (
            <p
              role="status"
              aria-live="polite"
              className="rounded-md border border-emerald-300 bg-emerald-50 px-3 py-2 text-xs text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-200"
            >
              {status}
            </p>
          ) : null}

          <Button type="submit" className="w-full" disabled={submitting}>
            {submitting ? "Verifying..." : "Verify email"}
          </Button>
        </form>
      </CardContent>
      <CardFooter className="text-xs text-zinc-600 dark:text-zinc-300">
        <Link href="/auth/login" className="underline hover:text-emerald-700 dark:hover:text-emerald-400">
          Return to sign in
        </Link>
      </CardFooter>
    </Card>
  );
}

export function PasswordResetForms({
  client = apiClient,
}: {
  client?: VelqoraApiClient;
}) {
  const [email, setEmail] = React.useState("");
  const [turnstileToken, setTurnstileToken] = React.useState("");
  const [reqStatus, setReqStatus] = React.useState<string | null>(null);
  const [reqError, setReqError] = React.useState<string | null>(null);
  const [reqBusy, setReqBusy] = React.useState(false);

  const [resetToken, setResetToken] = React.useState("");
  const [newPassword, setNewPassword] = React.useState("");
  const [confirmStatus, setConfirmStatus] = React.useState<string | null>(null);
  const [confirmError, setConfirmError] = React.useState<string | null>(null);
  const [confirmBusy, setConfirmBusy] = React.useState(false);

  const handleRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!turnstileToken) {
      setReqError("Please complete the human verification check first.");
      return;
    }
    setReqBusy(true);
    setReqError(null);
    setReqStatus(null);
    try {
      const res = await client.requestPasswordReset({
        email: email.trim(),
        turnstile_token: turnstileToken,
      });
      setReqStatus(
        res.message ||
          "If an account matches that address, a password reset link has been sent."
      );
    } catch {
      setReqError("Unable to process password reset request right now.");
    } finally {
      setReqBusy(false);
    }
  };

  const handleConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    setConfirmBusy(true);
    setConfirmError(null);
    setConfirmStatus(null);
    try {
      await client.confirmPasswordReset({
        token: resetToken.trim(),
        new_password: newPassword,
      });
      setNewPassword("");
      setResetToken("");
      setConfirmStatus("Password updated. All previous sessions were revoked.");
    } catch {
      setConfirmError("Reset token is invalid or has expired.");
    } finally {
      setConfirmBusy(false);
    }
  };

  return (
    <div className="mx-auto grid max-w-4xl gap-6 md:grid-cols-2">
      <Card>
        <CardHeader>
          <div className="flex items-center gap-2">
            <KeyRound
              className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
              aria-hidden="true"
            />
            <CardTitle>Request password reset</CardTitle>
          </div>
          <CardDescription>
            Receive a short-lived, single-use reset token by email.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleRequest} className="space-y-4">
            <div>
              <label
                htmlFor="reset-email"
                className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
              >
                Email address
              </label>
              <Input
                id="reset-email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="mt-1.5"
              />
            </div>

            <TurnstileWidget
              idPrefix="reset-turnstile"
              token={turnstileToken}
              onToken={setTurnstileToken}
            />

            {reqError ? (
              <p role="alert" aria-live="assertive" className="text-xs text-red-700 dark:text-red-300">
                {reqError}
              </p>
            ) : null}
            {reqStatus ? (
              <p role="status" aria-live="polite" className="text-xs text-emerald-800 dark:text-emerald-300">
                {reqStatus}
              </p>
            ) : null}

            <Button type="submit" className="w-full" disabled={reqBusy}>
              {reqBusy ? "Sending..." : "Send reset link"}
            </Button>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Confirm new password</CardTitle>
          <CardDescription>
            Enter your reset token and choose a new password (12+ characters).
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleConfirm} className="space-y-4">
            <div>
              <label
                htmlFor="reset-token"
                className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
              >
                Reset token
              </label>
              <Input
                id="reset-token"
                type="text"
                autoComplete="off"
                required
                value={resetToken}
                onChange={(e) => setResetToken(e.target.value)}
                className="mt-1.5"
              />
            </div>

            <div>
              <label
                htmlFor="reset-new-password"
                className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
              >
                New password
              </label>
              <Input
                id="reset-new-password"
                type="password"
                autoComplete="new-password"
                minLength={12}
                required
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                className="mt-1.5"
              />
            </div>

            {confirmError ? (
              <p role="alert" aria-live="assertive" className="text-xs text-red-700 dark:text-red-300">
                {confirmError}
              </p>
            ) : null}
            {confirmStatus ? (
              <p role="status" aria-live="polite" className="text-xs text-emerald-800 dark:text-emerald-300">
                {confirmStatus}
              </p>
            ) : null}

            <Button type="submit" className="w-full" disabled={confirmBusy}>
              {confirmBusy ? "Updating..." : "Update password"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}
