"use client";

import * as React from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  Copy,
  Download,
  Flag,
  Loader2,
  Mic,
  ShieldAlert,
  ShieldCheck,
  Upload,
  Volume2,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  studiosClient,
  type MediaScanStatus,
  type StudiosApiClient,
  type VoiceSttResponse,
  type VoiceTtsFormat,
  type VoiceTtsResponse,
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
import { ReportTakedownModal } from "./ReportTakedownModal";

const MAX_AUDIO_BYTES = 25 * 1024 * 1024;
const ALLOWED_AUDIO_EXT = /\.(mp3|wav|ogg|m4a|webm)$/i;

const VOICE_OPTIONS = [
  { id: "en-alloy", label: "English — Alloy (Balanced)" },
  { id: "en-nova", label: "English — Nova (Warm Studio)" },
  { id: "hi-anushka", label: "Hindi / Indic — Anushka (Sarvam Bulbul)" },
  { id: "ta-kavya", label: "Tamil / Indic — Kavya (Sarvam Bulbul)" },
  { id: "multilingual-studio", label: "Multilingual — Gradium Studio" },
] as const;

export function VoiceStudio({
  client = studiosClient,
  pollIntervalMs = 1200,
  initialTab = "stt",
}: {
  client?: StudiosApiClient;
  pollIntervalMs?: number;
  initialTab?: "stt" | "tts";
}) {
  const [activeTab, setActiveTab] = React.useState<"stt" | "tts">(initialTab);

  // STT state
  const [selectedFile, setSelectedFile] = React.useState<File | null>(null);
  const [summarize, setSummarize] = React.useState(true);
  const [language, setLanguage] = React.useState("");
  const [scanStatus, setScanStatus] = React.useState<MediaScanStatus | null>(null);
  const [sttBusy, setSttBusy] = React.useState(false);
  const [sttStatusText, setSttStatusText] = React.useState("");
  const [sttError, setSttError] = React.useState<string | null>(null);
  const [sttResult, setSttResult] = React.useState<VoiceSttResponse | null>(null);
  const [copiedTranscript, setCopiedTranscript] = React.useState(false);

  // TTS state
  const [ttsText, setTtsText] = React.useState("");
  const [voiceId, setVoiceId] = React.useState<string>("en-alloy");
  const [ttsFormat, setTtsFormat] = React.useState<VoiceTtsFormat>("mp3");
  const [ttsBusy, setTtsBusy] = React.useState(false);
  const [ttsStatusText, setTtsStatusText] = React.useState("");
  const [ttsError, setTtsError] = React.useState<string | null>(null);
  const [ttsResult, setTtsResult] = React.useState<VoiceTtsResponse | null>(null);

  const [reportTarget, setReportTarget] = React.useState<{
    assetId: string;
    label: string;
  } | null>(null);

  const handleAudioFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0] ?? null;
    setSttError(null);
    setSttResult(null);
    setScanStatus(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    if (!ALLOWED_AUDIO_EXT.test(file.name)) {
      setSelectedFile(null);
      setSttError("Unsupported audio format. Allowed: mp3, wav, ogg, m4a, webm.");
      return;
    }
    if (file.size > MAX_AUDIO_BYTES) {
      setSelectedFile(null);
      setSttError("Audio file exceeds the 25 MB upload limit.");
      return;
    }
    setSelectedFile(file);
  };

  const handleRunStt = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!selectedFile) return;

    setSttBusy(true);
    setSttError(null);
    setSttResult(null);
    setScanStatus("pending_scan");
    setSttStatusText("Uploading audio to private R2 quarantine...");

    try {
      const uploaded = await client.uploadMedia(selectedFile, {
        studioType: "audio_stt",
      });
      let currentStatus: MediaScanStatus = uploaded.scan_status;
      setScanStatus(currentStatus);

      if (currentStatus === "pending_scan") {
        setSttStatusText("Scanning file with ClamAV malware guard...");
        for (let attempt = 0; attempt < 20; attempt += 1) {
          await new Promise((resolve) => setTimeout(resolve, pollIntervalMs));
          const latest = await client.getMediaAsset(uploaded.asset_id);
          currentStatus = latest.scan_status;
          setScanStatus(currentStatus);
          if (currentStatus !== "pending_scan") {
            break;
          }
        }
      }

      if (currentStatus === "infected" || currentStatus === "scan_failed") {
        setSttError(
          "Blocked: Malware detected during ClamAV verification. File has been quarantined and deleted."
        );
        setSttStatusText("Blocked: Malware detected");
        return;
      }

      if (currentStatus !== "clean") {
        setSttError(
          "ClamAV scan is still pending. Please retry transcription in a few seconds."
        );
        setSttStatusText("Scan still pending.");
        return;
      }

      setSttStatusText("Verified Clean — transcribing audio...");
      const transcriptRes = await client.transcribeVoice({
        asset_id: uploaded.asset_id,
        language: language.trim() || null,
        summarize,
      });
      setSttResult(transcriptRes);
      setSttStatusText(
        `Transcribed via ${transcriptRes.provider_id} (${transcriptRes.model_id}).`
      );
    } catch (err) {
      setSttError(
        err instanceof ApiError
          ? err.message
          : "Voice transcription failed. Please try again."
      );
      setSttStatusText("");
    } finally {
      setSttBusy(false);
    }
  };

  const handleCopyTranscript = async () => {
    if (!sttResult?.transcript) return;
    try {
      await navigator.clipboard.writeText(sttResult.transcript);
      setCopiedTranscript(true);
      setTimeout(() => setCopiedTranscript(false), 1800);
    } catch {
      // Clipboard API unavailable in headless contexts
    }
  };

  const handleRunTts = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!ttsText.trim()) return;
    setTtsBusy(true);
    setTtsError(null);
    setTtsStatusText("Synthesizing audio across configured TTS providers...");
    try {
      const res = await client.synthesizeSpeech({
        text: ttsText.trim(),
        voice_id: voiceId,
        format: ttsFormat,
      });
      setTtsResult(res);
      setTtsStatusText(
        `Audio synthesized via ${res.provider_id} (${res.model_id}).`
      );
    } catch (err) {
      setTtsError(
        err instanceof ApiError
          ? err.message
          : "Speech synthesis failed. Check your connected Voice Studio keys."
      );
      setTtsStatusText("");
    } finally {
      setTtsBusy(false);
    }
  };

  return (
    <div className="space-y-6" data-testid="voice-studio">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Mic
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Voice &amp; Audio Studio</CardTitle>
            </div>
            <Badge variant="success">ClamAV Quarantined STT • Multilingual TTS</Badge>
          </div>
          <CardDescription>
            Transcribe audio clips with automated summaries and action items, or
            synthesize English and Indic speech into MP3/WAV stored in private R2.
          </CardDescription>
        </CardHeader>

        <CardContent className="space-y-5">
          <div
            role="tablist"
            aria-label="Voice Studio modes"
            className="inline-flex rounded-lg border border-zinc-200 bg-zinc-50 p-1 dark:border-zinc-800 dark:bg-zinc-950"
          >
            <button
              type="button"
              role="tab"
              id="voice-tab-stt"
              aria-selected={activeTab === "stt"}
              aria-controls="voice-panel-stt"
              onClick={() => setActiveTab("stt")}
              className={`rounded-md px-3.5 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 sm:text-sm ${
                activeTab === "stt"
                  ? "bg-emerald-700 text-white dark:bg-emerald-500 dark:text-zinc-950"
                  : "text-zinc-700 hover:text-zinc-950 dark:text-zinc-300 dark:hover:text-zinc-50"
              }`}
            >
              Speech-to-Text (STT)
            </button>
            <button
              type="button"
              role="tab"
              id="voice-tab-tts"
              aria-selected={activeTab === "tts"}
              aria-controls="voice-panel-tts"
              onClick={() => setActiveTab("tts")}
              className={`rounded-md px-3.5 py-1.5 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 sm:text-sm ${
                activeTab === "tts"
                  ? "bg-emerald-700 text-white dark:bg-emerald-500 dark:text-zinc-950"
                  : "text-zinc-700 hover:text-zinc-950 dark:text-zinc-300 dark:hover:text-zinc-50"
              }`}
            >
              Text-to-Speech (TTS)
            </button>
          </div>

          {activeTab === "stt" ? (
            <div
              role="tabpanel"
              id="voice-panel-stt"
              aria-labelledby="voice-tab-stt"
              className="space-y-4"
            >
              <form onSubmit={(e) => void handleRunStt(e)} className="space-y-4">
                <div className="rounded-xl border-2 border-dashed border-zinc-300 bg-zinc-50/70 p-5 text-center dark:border-zinc-700 dark:bg-zinc-950/60">
                  <Upload
                    className="mx-auto h-6 w-6 text-zinc-500 dark:text-zinc-400"
                    aria-hidden="true"
                  />
                  <label
                    htmlFor="voice-stt-file-input"
                    className="mt-2 block cursor-pointer text-sm font-semibold text-zinc-900 dark:text-zinc-100"
                  >
                    Upload audio file (MP3, WAV, OGG, M4A, WEBM — up to 25 MB)
                  </label>
                  <input
                    id="voice-stt-file-input"
                    data-testid="stt-file-input"
                    type="file"
                    accept=".mp3,.wav,.ogg,.m4a,.webm,audio/*"
                    onChange={handleAudioFileChange}
                    className="mt-2 text-xs text-zinc-700 file:mr-3 file:rounded-md file:border-0 file:bg-emerald-700 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-emerald-800 dark:text-zinc-300 dark:file:bg-emerald-500 dark:file:text-zinc-950"
                  />
                  {selectedFile ? (
                    <p className="mt-2 text-xs text-zinc-600 dark:text-zinc-400">
                      Selected: <span className="font-medium">{selectedFile.name}</span>
                    </p>
                  ) : null}
                </div>

                <div className="flex flex-wrap items-center justify-between gap-4">
                  <div className="flex flex-wrap items-center gap-4">
                    <label className="flex items-center gap-2 text-xs text-zinc-700 dark:text-zinc-300">
                      <input
                        type="checkbox"
                        checked={summarize}
                        onChange={(e) => setSummarize(e.target.checked)}
                        className="h-4 w-4 rounded border-zinc-400 text-emerald-700 focus:ring-emerald-600"
                      />
                      <span>Generate executive summary &amp; action items</span>
                    </label>
                    <div className="flex items-center gap-2">
                      <label
                        htmlFor="stt-language-input"
                        className="text-xs font-medium text-zinc-700 dark:text-zinc-300"
                      >
                        Language (optional)
                      </label>
                      <input
                        id="stt-language-input"
                        type="text"
                        value={language}
                        onChange={(e) => setLanguage(e.target.value)}
                        placeholder="e.g. en, hi"
                        className="w-24 rounded-md border border-zinc-300 bg-white px-2.5 py-1 text-xs text-zinc-950 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                      />
                    </div>
                  </div>

                  <Button
                    type="submit"
                    disabled={sttBusy || !selectedFile}
                    data-testid="run-stt-btn"
                  >
                    {sttBusy ? (
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    ) : (
                      <Mic className="h-4 w-4" aria-hidden="true" />
                    )}
                    <span>{sttBusy ? "Scanning & Transcribing..." : "Scan & Transcribe"}</span>
                  </Button>
                </div>
              </form>

              <div
                role="status"
                aria-live="polite"
                data-testid="clamav-scan-status"
                className="flex flex-wrap items-center gap-2 text-xs"
              >
                {scanStatus === "pending_scan" ? (
                  <Badge variant="warning">
                    <Loader2 className="mr-1 h-3 w-3 animate-spin" aria-hidden="true" />
                    Scanning file...
                  </Badge>
                ) : null}
                {scanStatus === "clean" ? (
                  <Badge variant="success">
                    <ShieldCheck className="mr-1 h-3 w-3" aria-hidden="true" />
                    Verified Clean
                  </Badge>
                ) : null}
                {scanStatus === "infected" || scanStatus === "scan_failed" ? (
                  <Badge variant="destructive">
                    <ShieldAlert className="mr-1 h-3 w-3" aria-hidden="true" />
                    Blocked: Malware detected
                  </Badge>
                ) : null}
                {sttStatusText ? (
                  <span className="text-zinc-600 dark:text-zinc-300">
                    {sttStatusText}
                  </span>
                ) : null}
              </div>

              {sttError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{sttError}</span>
                </div>
              ) : null}

              {sttResult ? (
                <div
                  data-testid="stt-results"
                  className="grid gap-4 md:grid-cols-2"
                >
                  <Card className="md:col-span-2">
                    <CardHeader className="flex flex-row items-center justify-between space-y-0 pb-2">
                      <CardTitle className="text-sm">Transcript</CardTitle>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => void handleCopyTranscript()}
                      >
                        {copiedTranscript ? (
                          <Check className="h-3.5 w-3.5" aria-hidden="true" />
                        ) : (
                          <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                        )}
                        <span>{copiedTranscript ? "Copied" : "Copy Transcript"}</span>
                      </Button>
                    </CardHeader>
                    <CardContent>
                      <p className="whitespace-pre-wrap text-sm text-zinc-800 dark:text-zinc-200">
                        {sttResult.transcript}
                      </p>
                    </CardContent>
                  </Card>

                  {sttResult.summary ? (
                    <Card>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">Summary</CardTitle>
                      </CardHeader>
                      <CardContent>
                        <p className="text-sm text-zinc-700 dark:text-zinc-300">
                          {sttResult.summary}
                        </p>
                      </CardContent>
                    </Card>
                  ) : null}

                  {sttResult.action_items.length > 0 ? (
                    <Card>
                      <CardHeader className="pb-2">
                        <CardTitle className="text-sm">Action Items</CardTitle>
                      </CardHeader>
                      <CardContent>
                        <ul className="space-y-1.5 text-sm text-zinc-700 dark:text-zinc-300">
                          {sttResult.action_items.map((item, idx) => (
                            <li key={idx} className="flex items-start gap-2">
                              <CheckCircle2
                                className="mt-0.5 h-4 w-4 shrink-0 text-emerald-700 dark:text-emerald-400"
                                aria-hidden="true"
                              />
                              <span>{item}</span>
                            </li>
                          ))}
                        </ul>
                      </CardContent>
                    </Card>
                  ) : null}
                </div>
              ) : null}
            </div>
          ) : (
            <div
              role="tabpanel"
              id="voice-panel-tts"
              aria-labelledby="voice-tab-tts"
              className="space-y-4"
            >
              <form onSubmit={(e) => void handleRunTts(e)} className="space-y-4">
                <div>
                  <label
                    htmlFor="tts-script-input"
                    className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                  >
                    Script to Synthesize
                  </label>
                  <textarea
                    id="tts-script-input"
                    rows={4}
                    maxLength={5000}
                    value={ttsText}
                    onChange={(e) => setTtsText(e.target.value)}
                    placeholder="Enter narration, announcement, or multilingual speech script..."
                    className="mt-1.5 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-400"
                  />
                </div>

                <div className="grid gap-4 sm:grid-cols-2">
                  <div>
                    <label
                      htmlFor="tts-voice-select"
                      className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                    >
                      Voice (English &amp; Indic/Multilingual)
                    </label>
                    <select
                      id="tts-voice-select"
                      value={voiceId}
                      onChange={(e) => setVoiceId(e.target.value)}
                      className="mt-1.5 w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                    >
                      {VOICE_OPTIONS.map((v) => (
                        <option key={v.id} value={v.id}>
                          {v.label}
                        </option>
                      ))}
                    </select>
                  </div>

                  <fieldset>
                    <legend className="text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                      Output Format
                    </legend>
                    <div className="mt-1.5 flex gap-2">
                      {(["mp3", "wav"] as const).map((fmt) => (
                        <Button
                          key={fmt}
                          type="button"
                          size="sm"
                          variant={ttsFormat === fmt ? "primary" : "outline"}
                          aria-pressed={ttsFormat === fmt}
                          onClick={() => setTtsFormat(fmt)}
                        >
                          {fmt.toUpperCase()}
                        </Button>
                      ))}
                    </div>
                  </fieldset>
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p
                    role="status"
                    aria-live="polite"
                    className="text-xs text-zinc-600 dark:text-zinc-300"
                  >
                    {ttsStatusText}
                  </p>
                  <Button
                    type="submit"
                    disabled={ttsBusy || !ttsText.trim()}
                    data-testid="synthesize-tts-btn"
                  >
                    {ttsBusy ? (
                      <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    ) : (
                      <Volume2 className="h-4 w-4" aria-hidden="true" />
                    )}
                    <span>{ttsBusy ? "Synthesizing..." : "Generate Audio"}</span>
                  </Button>
                </div>
              </form>

              {ttsError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{ttsError}</span>
                </div>
              ) : null}

              {ttsResult ? (
                <Card data-testid="tts-result-card">
                  <CardContent className="space-y-3 pt-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Badge variant="default">{ttsResult.provider_id}</Badge>
                        <Badge variant="success">
                          {ttsResult.format.toUpperCase()} • {ttsResult.voice_id}
                        </Badge>
                      </div>
                      <div className="flex items-center gap-2">
                        <Button asChild size="sm" variant="outline">
                          <a
                            href={ttsResult.download_url}
                            download={ttsResult.asset.original_filename}
                            rel="noopener noreferrer"
                          >
                            <Download className="h-3.5 w-3.5" aria-hidden="true" />
                            <span>Download {ttsResult.format.toUpperCase()}</span>
                          </a>
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          onClick={() =>
                            setReportTarget({
                              assetId: ttsResult.asset_id,
                              label: ttsResult.asset.original_filename,
                            })
                          }
                        >
                          <Flag className="h-3.5 w-3.5 text-red-700 dark:text-red-400" aria-hidden="true" />
                          <span>Report</span>
                        </Button>
                      </div>
                    </div>
                    <audio
                      controls
                      src={ttsResult.download_url}
                      aria-label="Synthesized speech preview"
                      className="w-full"
                    />
                  </CardContent>
                </Card>
              ) : null}
            </div>
          )}
        </CardContent>
      </Card>

      <ReportTakedownModal
        assetId={reportTarget?.assetId ?? null}
        assetLabel={reportTarget?.label}
        open={reportTarget !== null}
        onOpenChange={(open) => {
          if (!open) setReportTarget(null);
        }}
        onTakenDown={() => {
          setTtsResult(null);
          setTtsStatusText("Synthesized audio asset taken down and removed.");
        }}
        client={client}
      />
    </div>
  );
}
