"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { Download, ShieldAlert, Trash2 } from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  accountPrivacyClient,
  type AccountPrivacyClient,
} from "@/lib/account-privacy";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";

const REQUIRED_DELETE_PHRASE = "DELETE MY ACCOUNT";

const EXPORTED_ARCHIVE_FILES = [
  "profile.json (account email & routing metadata)",
  "keys_metadata.json (masked key previews & fingerprints only)",
  "conversations.json (folders, threads, and messages)",
  "documents.json (RAG document metadata)",
  "media_assets.json (private R2 media asset metadata)",
  "virtual_keys.json (key prefixes, scopes, and RPM limits)",
  "audit_log.json (immutable vault audit trail)",
] as const;

export function AccountPrivacyPanel({
  client = accountPrivacyClient,
  onAccountDeleted,
}: {
  client?: AccountPrivacyClient;
  onAccountDeleted?: () => void;
}) {
  const router = useRouter();
  const [exporting, setExporting] = React.useState(false);
  const [deleteDialogOpen, setDeleteDialogOpen] = React.useState(false);
  const [confirmPhrase, setConfirmPhrase] = React.useState("");
  const [deleting, setDeleting] = React.useState(false);
  const [statusMessage, setStatusMessage] = React.useState("");
  const [errorMessage, setErrorMessage] = React.useState("");

  const handleExport = async () => {
    setExporting(true);
    setErrorMessage("");
    setStatusMessage("Preparing your encrypted account data export...");
    try {
      const { blob, filename } = await client.exportAccountData();
      if (typeof window !== "undefined" && typeof URL.createObjectURL === "function") {
        const objectUrl = URL.createObjectURL(blob);
        const anchor = document.createElement("a");
        anchor.href = objectUrl;
        anchor.download = filename;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        URL.revokeObjectURL(objectUrl);
      }
      setStatusMessage(
        `Your GDPR export (${filename}) is ready and downloading.`
      );
    } catch (err) {
      if (err instanceof ApiError && err.reauthRequired) {
        setErrorMessage(
          "Step-up identity verification was cancelled. Please verify your identity to export your data."
        );
      } else if (err instanceof ApiError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Could not export account data. Please try again.");
      }
      setStatusMessage("");
    } finally {
      setExporting(false);
    }
  };

  const handleConfirmDelete = async (event: React.FormEvent) => {
    event.preventDefault();
    if (confirmPhrase !== REQUIRED_DELETE_PHRASE) {
      return;
    }
    setDeleting(true);
    setErrorMessage("");
    try {
      await client.deleteAccount(confirmPhrase);
      setDeleteDialogOpen(false);
      setConfirmPhrase("");
      setStatusMessage(
        "Account permanently deleted and encryption keys crypto-shredded."
      );
      if (onAccountDeleted) {
        onAccountDeleted();
      } else {
        router.push("/");
      }
    } catch (err) {
      if (err instanceof ApiError && err.reauthRequired) {
        setErrorMessage(
          "Step-up identity verification is required before permanently deleting your account."
        );
      } else if (err instanceof ApiError) {
        setErrorMessage(err.message);
      } else {
        setErrorMessage("Account deletion failed. Please try again.");
      }
    } finally {
      setDeleting(false);
    }
  };

  const phraseMatches = confirmPhrase === REQUIRED_DELETE_PHRASE;

  return (
    <div className="space-y-6">
      <header>
        <p className="text-sm font-semibold uppercase tracking-wide text-emerald-700 dark:text-emerald-400">
          GDPR &amp; Data Sovereignty
        </p>
        <h1 className="mt-1 text-3xl font-bold text-zinc-950 dark:text-zinc-50">
          Account Privacy &amp; Data Controls
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-zinc-700 dark:text-zinc-300">
          Export your structured account archive or permanently crypto-shred your
          encryption keys and erase your tenant data across all storage layers.
        </p>
      </header>

      <div role="status" aria-live="polite">
        {statusMessage && (
          <p className="rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-3 text-sm font-medium text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-100">
            {statusMessage}
          </p>
        )}
      </div>

      {errorMessage && (
        <div
          role="alert"
          className="rounded-lg border border-red-300 bg-red-50 px-4 py-3 text-sm font-medium text-red-950 dark:border-red-800 dark:bg-red-950/60 dark:text-red-100"
        >
          {errorMessage}
        </div>
      )}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-lg">
            <Download className="h-5 w-5 text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
            <span>Export My Data (GDPR ZIP)</span>
          </CardTitle>
          <CardDescription>
            Downloads a portable ZIP archive (`velqora-gdpr-export.zip`) scoped strictly
            to your account. Requires active step-up identity verification.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <ul className="list-inside list-disc space-y-1 text-xs text-zinc-700 dark:text-zinc-300 sm:text-sm">
            {EXPORTED_ARCHIVE_FILES.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
          <p className="rounded-md border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs text-zinc-700 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-300">
            Zero-Trust guarantee: Decrypted upstream API keys, wrapped DEKs, password
            hashes, and raw <code className="font-mono">uah_...</code> developer tokens are
            never included in your export.
          </p>
          <Button type="button" onClick={handleExport} disabled={exporting}>
            <Download className="h-4 w-4" aria-hidden="true" />
            <span>{exporting ? "Exporting ZIP..." : "Export My Data (ZIP)"}</span>
          </Button>
        </CardContent>
      </Card>

      <Card className="border-red-300 dark:border-red-900">
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-lg text-red-900 dark:text-red-200">
            <ShieldAlert className="h-5 w-5" aria-hidden="true" />
            <span>Danger Zone — Crypto-Shred &amp; Delete Account</span>
          </CardTitle>
          <CardDescription>
            Permanently destroys your wrapped per-user Data Encryption Key (DEK) in Zone 4,
            purges all private Cloudflare R2 files, erases all chat/RAG/virtual-key records,
            and revokes all active sessions. This cannot be undone.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button
            type="button"
            variant="destructive"
            onClick={() => {
              setConfirmPhrase("");
              setErrorMessage("");
              setDeleteDialogOpen(true);
            }}
          >
            <Trash2 className="h-4 w-4" aria-hidden="true" />
            <span>Delete Account &amp; Crypto-Shred</span>
          </Button>
        </CardContent>
      </Card>

      <Dialog
        open={deleteDialogOpen}
        onOpenChange={(open) => {
          if (!deleting) {
            setDeleteDialogOpen(open);
            if (!open) setConfirmPhrase("");
          }
        }}
      >
        <DialogContent aria-describedby="delete-account-dialog-desc">
          <DialogTitle>Confirm Permanent Account Crypto-Shred</DialogTitle>
          <DialogDescription id="delete-account-dialog-desc">
            Your encryption key (DEK), stored provider keys, private R2 uploads, and all
            chat and RAG histories will be permanently destroyed. Step-up identity
            verification is required.
          </DialogDescription>

          <form onSubmit={handleConfirmDelete} className="mt-4 space-y-4">
            <div className="space-y-1.5">
              <label
                htmlFor="delete-confirm-phrase"
                className="block text-sm font-medium text-zinc-900 dark:text-zinc-100"
              >
                Type <code className="font-mono font-bold">{REQUIRED_DELETE_PHRASE}</code>{" "}
                to confirm
              </label>
              <Input
                id="delete-confirm-phrase"
                value={confirmPhrase}
                onChange={(e) => setConfirmPhrase(e.target.value)}
                placeholder={REQUIRED_DELETE_PHRASE}
                autoComplete="off"
                disabled={deleting}
              />
            </div>

            <div className="flex flex-wrap justify-end gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={deleting}
                onClick={() => {
                  setDeleteDialogOpen(false);
                  setConfirmPhrase("");
                }}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                variant="destructive"
                disabled={!phraseMatches || deleting}
              >
                {deleting ? "Crypto-Shredding..." : "Permanently Delete Account"}
              </Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}
