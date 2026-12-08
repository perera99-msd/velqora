"use client";

import * as React from "react";
import Link from "next/link";
import {
  AlertCircle,
  Download,
  Film,
  Flag,
  KeyRound,
  Loader2,
  RefreshCw,
  ShieldAlert,
  Sparkles,
  Square,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  generateIdempotencyKey,
  studiosClient,
  type StudiosApiClient,
  type VideoAspectRatio,
  type VideoStudioJobResponse,
  type VideoStudioMode,
} from "@/lib/studios";
import { Badge } from "@/components/ui/badge";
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
import { ReportTakedownModal } from "./ReportTakedownModal";

const VIDEO_MODELS = [
  {
    id: "auto",
    label: "Auto Mode (Video Key or 4-Frame Storyboard Fallback)",
    isAlibaba: false,
  },
  {
    id: "cogvideox-flash",
    label: "BigModel CogVideoX-Flash (Free Video Flash)",
    isAlibaba: false,
  },
  {
    id: "wan-2.5-t2v",
    label: "Alibaba Cloud Wan 2.5 (Free Quota Only + Terms Required)",
    isAlibaba: true,
  },
  {
    id: "agnes-video-2.5-flash",
    label: "Agnes Video 2.5 Flash",
    isAlibaba: false,
  },
] as const;

const ASPECT_RATIOS: ReadonlyArray<VideoAspectRatio> = ["16:9", "9:16", "1:1"];

function statusLabel(status: VideoStudioJobResponse["status"]): string {
  switch (status) {
    case "queued":
      return "Queued";
    case "running":
      return "Generating";
    case "succeeded":
      return "Ready";
    case "timed_out":
      return "Timed Out";
    case "failed":
      return "Failed";
  }
}

export function VideoStudio({
  client = studiosClient,
  pollIntervalMs = 1500,
  initialJob = null,
}: {
  client?: StudiosApiClient;
  pollIntervalMs?: number;
  initialJob?: VideoStudioJobResponse | null;
}) {
  const [prompt, setPrompt] = React.useState("");
  const [aspectRatio, setAspectRatio] = React.useState<VideoAspectRatio>("16:9");
  const [durationSeconds, setDurationSeconds] = React.useState(5);
  const [modelId, setModelId] = React.useState("auto");
  const [mode, setMode] = React.useState<VideoStudioMode>("auto");

  const [alibabaModalOpen, setAlibabaModalOpen] = React.useState(false);
  const [alibabaAcknowledged, setAlibabaAcknowledged] = React.useState(false);

  const [submitting, setSubmitting] = React.useState(false);
  const [job, setJob] = React.useState<VideoStudioJobResponse | null>(initialJob);
  const [error, setError] = React.useState<string | null>(null);
  const [reportTarget, setReportTarget] = React.useState<{
    assetId: string;
    label: string;
  } | null>(null);

  const pollAbortRef = React.useRef(false);

  React.useEffect(() => {
    return () => {
      pollAbortRef.current = true;
    };
  }, []);

  const isAlibabaSelected = modelId === "wan-2.5-t2v";

  const pollUntilTerminal = React.useCallback(
    async (jobId: string) => {
      pollAbortRef.current = false;
      for (let attempt = 0; attempt < 40; attempt += 1) {
        if (pollAbortRef.current) return;
        await new Promise((resolve) => setTimeout(resolve, pollIntervalMs));
        if (pollAbortRef.current) return;
        try {
          const latest = await client.getVideoJob(jobId);
          setJob(latest);
          if (
            latest.status === "succeeded" ||
            latest.status === "failed" ||
            latest.status === "timed_out"
          ) {
            return;
          }
        } catch (err) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Lost connection while polling video job status."
          );
          return;
        }
      }
    },
    [client, pollIntervalMs]
  );

  const executeSubmit = async (ackAlibaba: boolean) => {
    if (!prompt.trim()) return;
    setSubmitting(true);
    setError(null);
    pollAbortRef.current = true;

    try {
      const idemKey = generateIdempotencyKey("vid");
      const submitted = await client.submitVideoJob(
        {
          prompt: prompt.trim(),
          aspect_ratio: aspectRatio,
          duration_seconds: durationSeconds,
          model_id: modelId,
          mode,
          fallback_to_storyboard: true,
          acknowledge_free_quota_terms: ackAlibaba,
        },
        idemKey
      );
      setJob(submitted);
      if (submitted.status === "queued" || submitted.status === "running") {
        void pollUntilTerminal(submitted.job_id);
      }
    } catch (err) {
      if (err instanceof ApiError && err.code === "terms_acknowledgment_required") {
        setAlibabaModalOpen(true);
      } else {
        setError(
          err instanceof ApiError
            ? err.message
            : "Video Studio submission failed. Please try again."
        );
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleFormSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!prompt.trim()) return;
    if (isAlibabaSelected && !alibabaAcknowledged) {
      setAlibabaModalOpen(true);
      return;
    }
    void executeSubmit(alibabaAcknowledged);
  };

  const handleConfirmAlibabaTerms = () => {
    setAlibabaAcknowledged(true);
    setAlibabaModalOpen(false);
    void executeSubmit(true);
  };

  const handleCancelPolling = () => {
    pollAbortRef.current = true;
    setJob((prev) =>
      prev && (prev.status === "queued" || prev.status === "running")
        ? {
            ...prev,
            status: "failed",
            error_message: "Polling stopped by user. You can retry with a new job.",
          }
        : prev
    );
  };

  const handleTakenDown = (assetId: string) => {
    setJob((prev) => {
      if (!prev) return null;
      if (prev.asset_id === assetId) {
        return { ...prev, asset_id: null, download_url: null };
      }
      return {
        ...prev,
        frames: prev.frames.filter((f) => f.asset_id !== assetId),
      };
    });
  };

  return (
    <div className="space-y-6" data-testid="video-studio">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Film
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Async Video Studio</CardTitle>
            </div>
            <Badge variant="success">
              Idempotent Queue • 4-Frame Storyboard Fallback
            </Badge>
          </div>
          <CardDescription>
            Generate short cinematic clips asynchronously via your BYOK video
            provider, or automatically render a 4-frame Image Studio Storyboard
            when no video key is connected.
          </CardDescription>
        </CardHeader>

        <CardContent>
          <form onSubmit={handleFormSubmit} className="space-y-4">
            <div>
              <label
                htmlFor="video-prompt-input"
                className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
              >
                Video Scene Prompt
              </label>
              <textarea
                id="video-prompt-input"
                rows={3}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Describe camera movement, subject motion, and atmosphere..."
                className="mt-1.5 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-400"
              />
            </div>

            <div className="grid gap-4 sm:grid-cols-3">
              <fieldset>
                <legend className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                  Aspect Ratio
                </legend>
                <div className="mt-1.5 flex gap-1.5">
                  {ASPECT_RATIOS.map((ratio) => (
                    <Button
                      key={ratio}
                      type="button"
                      size="sm"
                      variant={aspectRatio === ratio ? "primary" : "outline"}
                      aria-pressed={aspectRatio === ratio}
                      onClick={() => setAspectRatio(ratio)}
                    >
                      {ratio}
                    </Button>
                  ))}
                </div>
              </fieldset>

              <div>
                <label
                  htmlFor="video-duration-select"
                  className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                >
                  Duration &amp; Mode
                </label>
                <div className="mt-1.5 flex gap-2">
                  <select
                    id="video-duration-select"
                    value={durationSeconds}
                    onChange={(e) => setDurationSeconds(Number(e.target.value))}
                    className="w-24 rounded-md border border-zinc-300 bg-white px-2.5 py-2 text-sm text-zinc-950 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                  >
                    <option value={5}>5s</option>
                    <option value={10}>10s</option>
                  </select>
                  <select
                    aria-label="Generation mode"
                    value={mode}
                    onChange={(e) => setMode(e.target.value as VideoStudioMode)}
                    className="flex-1 rounded-md border border-zinc-300 bg-white px-2.5 py-2 text-sm text-zinc-950 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                  >
                    <option value="auto">Auto (Video / Storyboard)</option>
                    <option value="storyboard">4-Frame Storyboard</option>
                  </select>
                </div>
              </div>

              <div>
                <label
                  htmlFor="video-model-select"
                  className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                >
                  Video Model
                </label>
                <select
                  id="video-model-select"
                  value={modelId}
                  onChange={(e) => setModelId(e.target.value)}
                  className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                >
                  {VIDEO_MODELS.map((m) => (
                    <option key={m.id} value={m.id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex justify-end">
              <Button
                type="submit"
                disabled={submitting || !prompt.trim()}
                data-testid="submit-video-job-btn"
              >
                {submitting ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Sparkles className="h-4 w-4" aria-hidden="true" />
                )}
                <span>{submitting ? "Submitting..." : "Generate Video"}</span>
              </Button>
            </div>
          </form>

          {error ? (
            <div
              role="alert"
              className="mt-4 flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {job ? (
        <Card data-testid="video-job-status-card">
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <CardTitle className="text-base">
                  {job.mode === "storyboard"
                    ? "4-Frame Storyboard Fallback"
                    : "Video Generation Job"}
                </CardTitle>
                <Badge
                  variant={
                    job.status === "succeeded"
                      ? "success"
                      : job.status === "failed" || job.status === "timed_out"
                        ? "destructive"
                        : "warning"
                  }
                  data-testid="video-job-status-badge"
                >
                  {statusLabel(job.status)}
                </Badge>
              </div>
              <div className="flex items-center gap-2">
                {job.status === "queued" || job.status === "running" ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={handleCancelPolling}
                  >
                    <Square className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Cancel</span>
                  </Button>
                ) : null}
                {job.status === "failed" || job.status === "timed_out" ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => void executeSubmit(alibabaAcknowledged)}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Retry</span>
                  </Button>
                ) : null}
              </div>
            </div>
          </CardHeader>

          <CardContent className="space-y-4">
            <div role="status" aria-live="polite" className="space-y-2">
              <div className="flex items-center justify-between text-xs text-zinc-600 dark:text-zinc-300">
                <span>
                  Status: <strong>{statusLabel(job.status)}</strong> ({job.progress_pct}%)
                </span>
                {job.provider_id ? <span>Provider: {job.provider_id}</span> : null}
              </div>
              <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800">
                <div
                  className="h-full bg-emerald-700 transition-all dark:bg-emerald-500"
                  style={{ width: `${Math.min(100, Math.max(5, job.progress_pct))}%` }}
                />
              </div>
            </div>

            {job.error_message ? (
              <div
                role="alert"
                className="rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
              >
                {job.error_message}
              </div>
            ) : null}

            {job.mode === "video" && job.status === "succeeded" && job.download_url ? (
              <div className="space-y-3" data-testid="video-player-section">
                <video
                  controls
                  src={job.download_url}
                  aria-label="Generated video preview"
                  className="w-full max-w-2xl rounded-lg border border-zinc-200 bg-black dark:border-zinc-800"
                />
                <div className="flex flex-wrap gap-2">
                  <Button asChild size="sm" variant="outline">
                    <a
                      href={job.download_url}
                      download={`velqora-video-${job.job_id.slice(0, 8)}.mp4`}
                      rel="noopener noreferrer"
                    >
                      <Download className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Download MP4</span>
                    </a>
                  </Button>
                  {job.asset_id ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() =>
                        setReportTarget({
                          assetId: job.asset_id!,
                          label: `Video ${job.job_id.slice(0, 8)}`,
                        })
                      }
                    >
                      <Flag className="h-3.5 w-3.5 text-red-700 dark:text-red-400" aria-hidden="true" />
                      <span>Report / Takedown</span>
                    </Button>
                  ) : null}
                </div>
              </div>
            ) : null}

            {job.mode === "storyboard" && job.frames.length > 0 ? (
              <div className="space-y-4" data-testid="storyboard-fallback-grid">
                <div className="grid gap-4 sm:grid-cols-2">
                  {job.frames.map((frame) => (
                    <div
                      key={frame.asset_id}
                      data-testid={`storyboard-frame-${frame.frame_index}`}
                      className="overflow-hidden rounded-xl border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950"
                    >
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={frame.download_url}
                        alt={`Storyboard Frame ${frame.frame_index}: ${frame.scene_description}`}
                        className="aspect-video w-full object-cover"
                      />
                      <div className="space-y-2 p-3">
                        <div className="flex items-center justify-between">
                          <Badge variant="default">
                            Frame {frame.frame_index} / 4
                          </Badge>
                          <span className="text-[11px] text-zinc-600 dark:text-zinc-400">
                            {frame.provider_id}
                          </span>
                        </div>
                        <p className="text-xs text-zinc-700 dark:text-zinc-300">
                          {frame.scene_description}
                        </p>
                        <div className="flex items-center gap-2">
                          <Button asChild size="sm" variant="outline">
                            <a
                              href={frame.download_url}
                              download={`storyboard-frame-${frame.frame_index}.png`}
                              rel="noopener noreferrer"
                            >
                              <Download className="h-3.5 w-3.5" aria-hidden="true" />
                              <span>Download</span>
                            </a>
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="ghost"
                            onClick={() =>
                              setReportTarget({
                                assetId: frame.asset_id,
                                label: `Storyboard Frame ${frame.frame_index}`,
                              })
                            }
                          >
                            <Flag className="h-3.5 w-3.5 text-red-700 dark:text-red-400" aria-hidden="true" />
                            <span>Report</span>
                          </Button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-amber-300 bg-amber-50/90 px-4 py-3 text-xs text-amber-950 dark:border-amber-800 dark:bg-amber-950/50 dark:text-amber-100">
                  <div className="flex items-center gap-2">
                    <KeyRound className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      Want full motion video? Connect a free Tier 3 video key
                      (BigModel CogVideoX-Flash or Alibaba Wan) in Key Onboarding.
                    </span>
                  </div>
                  <Button asChild size="sm" variant="outline">
                    <Link href="/onboarding">Add Video Key →</Link>
                  </Button>
                </div>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : (
        <Card data-testid="video-studio-empty">
          <CardContent className="py-8 text-center text-sm text-zinc-600 dark:text-zinc-300">
            Enter a scene prompt above to enqueue an async video clip or generate
            a 4-frame Storyboard Fallback.
          </CardContent>
        </Card>
      )}

      {/* Alibaba Cloud Free-Quota Guard Modal */}
      <Dialog open={alibabaModalOpen} onOpenChange={setAlibabaModalOpen}>
        <DialogContent data-testid="alibaba-free-quota-modal">
          <div className="flex items-start gap-2.5">
            <ShieldAlert
              className="mt-0.5 h-5 w-5 shrink-0 text-amber-700 dark:text-amber-400"
              aria-hidden="true"
            />
            <div>
              <DialogTitle>Enable Free Quota Only + Card Terms</DialogTitle>
              <DialogDescription>
                Alibaba Cloud Model Studio (Wan 2.5) requires a card on file and
                explicit &ldquo;Free Quota Only&rdquo; protection enabled in your
                Alibaba Cloud console to prevent unexpected overage billing.
              </DialogDescription>
            </div>
          </div>

          <p className="mt-3 text-xs text-zinc-700 dark:text-zinc-300">
            By continuing, you confirm that you have enabled Free Quota Only mode
            on your Alibaba Cloud Model Studio account and accept the provider
            terms.
          </p>

          <div className="mt-5 flex justify-end gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => setAlibabaModalOpen(false)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              size="sm"
              onClick={handleConfirmAlibabaTerms}
              data-testid="confirm-alibaba-terms-btn"
            >
              Enable Free Quota Only &amp; Continue
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <ReportTakedownModal
        assetId={reportTarget?.assetId ?? null}
        assetLabel={reportTarget?.label}
        open={reportTarget !== null}
        onOpenChange={(open) => {
          if (!open) setReportTarget(null);
        }}
        onTakenDown={handleTakenDown}
        client={client}
      />
    </div>
  );
}
