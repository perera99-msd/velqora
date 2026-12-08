"use client";

import * as React from "react";
import { AlertTriangle, ShieldAlert } from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  studiosClient,
  type ContentReportReason,
  type StudiosApiClient,
} from "@/lib/studios";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";

const REPORT_REASONS: ReadonlyArray<{
  value: ContentReportReason;
  label: string;
}> = [
  { value: "unsafe_content", label: "Unsafe or inappropriate content" },
  { value: "copyright", label: "Copyright or trademark concern" },
  { value: "harmful", label: "Harmful, abusive, or deceptive output" },
  { value: "other", label: "Other safety concern" },
];

export function ReportTakedownModal({
  assetId,
  assetLabel,
  open,
  onOpenChange,
  onTakenDown,
  client = studiosClient,
}: {
  assetId: string | null;
  assetLabel?: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onTakenDown: (assetId: string) => void;
  client?: StudiosApiClient;
}) {
  const [reason, setReason] = React.useState<ContentReportReason>("unsafe_content");
  const [notes, setNotes] = React.useState("");
  const [takedownImmediately, setTakedownImmediately] = React.useState(true);
  const [submitting, setSubmitting] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);

  React.useEffect(() => {
    if (open) {
      setReason("unsafe_content");
      setNotes("");
      setTakedownImmediately(true);
      setError(null);
    }
  }, [open, assetId]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!assetId) return;
    setSubmitting(true);
    setError(null);
    try {
      await client.reportMediaAsset(assetId, {
        reason,
        notes: notes.trim() || null,
        takedown_immediately: takedownImmediately,
      });
      onTakenDown(assetId);
      onOpenChange(false);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to submit report right now. Please try again."
      );
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent data-testid="report-takedown-modal">
        <div className="flex items-start gap-2.5">
          <ShieldAlert
            className="mt-0.5 h-5 w-5 shrink-0 text-red-700 dark:text-red-400"
            aria-hidden="true"
          />
          <div>
            <DialogTitle>Report &amp; Rapid Takedown</DialogTitle>
            <DialogDescription>
              Report {assetLabel ? `"${assetLabel}"` : "this media asset"} and
              immediately remove it from your private R2 storage.
            </DialogDescription>
          </div>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-4">
          <div>
            <label
              htmlFor="report-reason-select"
              className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
            >
              Reason
            </label>
            <select
              id="report-reason-select"
              value={reason}
              onChange={(e) => setReason(e.target.value as ContentReportReason)}
              className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
            >
              {REPORT_REASONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="report-notes-input"
              className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
            >
              Additional notes (optional)
            </label>
            <textarea
              id="report-notes-input"
              rows={3}
              maxLength={1000}
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Describe what should be reviewed or removed..."
              className="mt-1 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-400"
            />
          </div>

          <label className="flex items-start gap-2 text-xs text-zinc-700 dark:text-zinc-300">
            <input
              type="checkbox"
              checked={takedownImmediately}
              onChange={(e) => setTakedownImmediately(e.target.checked)}
              className="mt-0.5 h-4 w-4 rounded border-zinc-400 text-emerald-700 focus:ring-emerald-600"
            />
            <span>
              Immediately delete this asset from private R2 storage and revoke
              future download links.
            </span>
          </label>

          {error ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded-md border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              <AlertTriangle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          ) : null}

          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="destructive"
              size="sm"
              disabled={submitting}
              data-testid="confirm-takedown-btn"
            >
              {submitting ? "Submitting..." : "Confirm Report & Takedown"}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
