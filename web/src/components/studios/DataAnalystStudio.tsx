"use client";

import * as React from "react";
import {
  AlertCircle,
  BarChart3,
  Download,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Table2,
  Upload,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  powerAgentsClient,
  type DataAnalyzeResponse,
  type DataChartSpec,
  type PowerAgentsApiClient,
} from "@/lib/power-agents";
import type { MediaAssetSummary, MediaScanStatus } from "@/lib/studios";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

const MAX_TABULAR_BYTES = 20 * 1024 * 1024;
const ALLOWED_TABULAR_EXT = /\.(csv|xlsx)$/i;

const STARTER_ANALYSIS_PROMPTS = [
  "Summarize trends, detect anomalies, and clean missing values",
  "Compute column totals, averages, and chart key metrics",
  "Standardize headers, drop blank rows, and highlight outliers",
] as const;

function AccessibleChartCard({ chart }: { chart: DataChartSpec }) {
  const primaryY = chart.y_keys[0] ?? "";
  const numericPoints = chart.data.map((row, idx) => {
    const label = String(row[chart.x_key] ?? `Row ${idx + 1}`);
    const rawVal = row[primaryY];
    const value =
      typeof rawVal === "number"
        ? rawVal
        : Number.parseFloat(String(rawVal ?? "0")) || 0;
    return { label, value };
  });
  const maxVal = Math.max(
    1,
    ...numericPoints.map((pt) => Math.abs(pt.value))
  );

  return (
    <Card data-testid={`data-chart-${chart.chart_id}`}>
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <BarChart3
              className="h-4 w-4 text-emerald-700 dark:text-emerald-400"
              aria-hidden="true"
            />
            <CardTitle className="text-sm">{chart.title}</CardTitle>
          </div>
          <Badge variant="default">{chart.chart_type.toUpperCase()}</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-2.5">
        <div
          role="img"
          aria-label={`Chart: ${chart.title}`}
          className="space-y-2"
        >
          {numericPoints.slice(0, 12).map((pt, idx) => {
            const pct = Math.max(4, Math.round((Math.abs(pt.value) / maxVal) * 100));
            return (
              <div key={`${pt.label}-${idx}`} className="space-y-1 text-xs">
                <div className="flex items-center justify-between text-zinc-700 dark:text-zinc-300">
                  <span className="truncate font-medium">{pt.label}</span>
                  <span className="font-mono font-semibold">
                    {pt.value.toLocaleString()}
                  </span>
                </div>
                <div className="h-2.5 w-full overflow-hidden rounded-full bg-zinc-200 dark:bg-zinc-800">
                  <div
                    className="h-full rounded-full bg-emerald-700 dark:bg-emerald-500"
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}

export function DataAnalystStudio({
  client = powerAgentsClient,
  pollIntervalMs = 1000,
  initialResult = null,
}: {
  client?: PowerAgentsApiClient;
  pollIntervalMs?: number;
  initialResult?: DataAnalyzeResponse | null;
}) {
  const [cleanAsset, setCleanAsset] = React.useState<MediaAssetSummary | null>(
    null
  );
  const [scanStatus, setScanStatus] = React.useState<MediaScanStatus | null>(
    null
  );
  const [uploading, setUploading] = React.useState(false);
  const [prompt, setPrompt] = React.useState<string>(
    STARTER_ANALYSIS_PROMPTS[0]
  );
  const [analyzing, setAnalyzing] = React.useState(false);
  const [statusMessage, setStatusMessage] = React.useState("");
  const [error, setError] = React.useState<string | null>(null);
  const [result, setResult] = React.useState<DataAnalyzeResponse | null>(
    initialResult
  );

  const handleFileChange = async (
    event: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = event.target.files?.[0] ?? null;
    event.target.value = "";
    if (!file) return;

    setError(null);
    setCleanAsset(null);
    setResult(null);

    if (!ALLOWED_TABULAR_EXT.test(file.name)) {
      setError("Unsupported format. Upload a .csv or .xlsx spreadsheet.");
      return;
    }
    if (file.size > MAX_TABULAR_BYTES) {
      setError("Spreadsheet exceeds the 20 MB upload size limit.");
      return;
    }

    setUploading(true);
    setScanStatus("pending_scan");
    setStatusMessage("Uploading spreadsheet to private R2 quarantine...");

    try {
      const { asset, finalStatus } = await client.uploadAndPollCleanMedia(file, {
        pollIntervalMs,
        onScanStatus: (st) => setScanStatus(st),
      });

      if (finalStatus === "infected" || finalStatus === "scan_failed") {
        setError(
          "Blocked: Malware detected during ClamAV verification. Spreadsheet deleted."
        );
        setStatusMessage("Blocked: Malware detected");
        return;
      }
      if (finalStatus !== "clean") {
        setError("ClamAV scan is still pending. Please retry in a few seconds.");
        setStatusMessage("");
        return;
      }

      setCleanAsset(asset);
      setStatusMessage(`Verified Clean: ${asset.original_filename} ready for Zone 5 sandbox.`);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Spreadsheet upload failed. Please try again."
      );
      setStatusMessage("");
    } finally {
      setUploading(false);
    }
  };

  const handleRunAnalysis = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!cleanAsset || !prompt.trim()) return;
    setAnalyzing(true);
    setError(null);
    setStatusMessage("Running air-gapped Trust Zone 5 Python/Excel sandbox...");

    try {
      const res = await client.analyzeTabularData({
        asset_id: cleanAsset.asset_id,
        prompt: prompt.trim(),
      });
      setResult(res);
      setStatusMessage(
        `Analysis completed in ${res.execution_ms} ms (${res.sandbox_backend}).`
      );
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Data analysis sandbox execution failed."
      );
      setStatusMessage("");
    } finally {
      setAnalyzing(false);
    }
  };

  return (
    <div className="space-y-6" data-testid="data-analyst-studio">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Table2
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Data &amp; Excel Analyst Agent</CardTitle>
            </div>
            <Badge variant="success">
              Air-Gapped Zone 5 Sandbox • Private R2 cleaned.xlsx
            </Badge>
          </div>
          <CardDescription>
            Profile CSV and Excel spreadsheets behind ClamAV verification, run
            AST-validated analysis inside an isolated `--network=none` sandbox,
            and download `cleaned.xlsx`.
          </CardDescription>
        </CardHeader>

        <CardContent className="space-y-4">
          <div className="rounded-xl border-2 border-dashed border-zinc-300 bg-zinc-50/70 p-4 text-center dark:border-zinc-700 dark:bg-zinc-950/60">
            <Upload
              className="mx-auto h-5 w-5 text-zinc-500 dark:text-zinc-400"
              aria-hidden="true"
            />
            <label
              htmlFor="data-analyst-file-input"
              className="mt-1.5 block cursor-pointer text-sm font-semibold text-zinc-900 dark:text-zinc-100"
            >
              Upload CSV or Excel (.csv, .xlsx — up to 20 MB)
            </label>
            <input
              id="data-analyst-file-input"
              data-testid="data-file-input"
              type="file"
              accept=".csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              onChange={(e) => void handleFileChange(e)}
              disabled={uploading || analyzing}
              className="mt-2 text-xs text-zinc-700 file:mr-3 file:rounded-md file:border-0 file:bg-emerald-700 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-emerald-800 dark:text-zinc-300 dark:file:bg-emerald-500 dark:file:text-zinc-950"
            />
          </div>

          <div
            role="status"
            aria-live="polite"
            data-testid="data-scan-status"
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
            {statusMessage ? (
              <span className="text-zinc-600 dark:text-zinc-300">
                {statusMessage}
              </span>
            ) : null}
          </div>

          <form onSubmit={(e) => void handleRunAnalysis(e)} className="space-y-3">
            <div>
              <label
                htmlFor="data-prompt-input"
                className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
              >
                Analysis Instructions
              </label>
              <textarea
                id="data-prompt-input"
                rows={2}
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                className="mt-1.5 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
              />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap gap-1.5">
                {STARTER_ANALYSIS_PROMPTS.map((chip) => (
                  <Button
                    key={chip}
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => setPrompt(chip)}
                  >
                    {chip}
                  </Button>
                ))}
              </div>

              <Button
                type="submit"
                disabled={analyzing || uploading || !cleanAsset || !prompt.trim()}
                data-testid="run-data-analysis-btn"
              >
                {analyzing ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Sparkles className="h-4 w-4" aria-hidden="true" />
                )}
                <span>{analyzing ? "Running Sandbox..." : "Analyze in Sandbox"}</span>
              </Button>
            </div>
          </form>

          {error ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{error}</span>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {analyzing ? (
        <Card data-testid="data-sandbox-running">
          <CardContent className="flex items-center gap-3 py-6 text-sm text-zinc-700 dark:text-zinc-300">
            <Loader2 className="h-5 w-5 animate-spin text-emerald-700 dark:text-emerald-400" aria-hidden="true" />
            <span>
              Executing AST-validated script inside isolated Trust Zone 5 sandbox...
            </span>
          </CardContent>
        </Card>
      ) : null}

      {result ? (
        <div className="space-y-6" data-testid="data-analysis-results">
          {/* Schema Profile + Signed cleaned.xlsx Download */}
          <Card data-testid="data-schema-profile-card">
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div>
                  <CardTitle className="text-base">
                    Schema Profile: {result.schema_profile.filename}
                  </CardTitle>
                  <CardDescription>
                    {result.schema_profile.row_count} rows •{" "}
                    {result.schema_profile.column_count} columns
                  </CardDescription>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant="success" data-testid="sandbox-exec-badge">
                    Isolated Zone 5 Sandbox · {result.execution_ms} ms
                  </Badge>
                  <Button asChild size="sm">
                    <a
                      href={result.cleaned_download_url}
                      download="cleaned.xlsx"
                      rel="noopener noreferrer"
                      data-testid="download-cleaned-xlsx-btn"
                    >
                      <Download className="h-4 w-4" aria-hidden="true" />
                      <span>Download cleaned.xlsx</span>
                    </a>
                  </Button>
                </div>
              </div>
            </CardHeader>

            <CardContent className="space-y-4">
              {result.summary.headline ? (
                <p className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3.5 py-2 text-xs font-medium text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-100">
                  {result.summary.headline}
                </p>
              ) : null}

              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-zinc-200 text-zinc-700 dark:border-zinc-800 dark:text-zinc-300">
                      <th scope="col" className="py-2 pr-3 font-semibold">
                        Column
                      </th>
                      <th scope="col" className="px-3 py-2 font-semibold">
                        Inferred Type
                      </th>
                      <th scope="col" className="px-3 py-2 font-semibold">
                        Nulls
                      </th>
                      <th scope="col" className="py-2 pl-3 font-semibold">
                        Sample Values
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                    {result.schema_profile.columns.map((col) => (
                      <tr key={col.name}>
                        <td className="py-2 pr-3 font-mono font-semibold text-zinc-900 dark:text-zinc-100">
                          {col.name}
                        </td>
                        <td className="px-3 py-2">
                          <Badge variant="default">{col.dtype}</Badge>
                        </td>
                        <td className="px-3 py-2 text-zinc-700 dark:text-zinc-300">
                          {col.null_count}
                        </td>
                        <td className="py-2 pl-3 text-zinc-600 dark:text-zinc-400">
                          {col.sample_values.map(String).join(", ")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </CardContent>
          </Card>

          {/* Interactive Accessible Charts */}
          {result.charts.length > 0 ? (
            <div className="grid gap-4 md:grid-cols-2" data-testid="data-charts-grid">
              {result.charts.map((chart) => (
                <AccessibleChartCard key={chart.chart_id} chart={chart} />
              ))}
            </div>
          ) : null}
        </div>
      ) : !analyzing ? (
        <Card data-testid="data-analyst-empty">
          <CardContent className="py-8 text-center text-sm text-zinc-600 dark:text-zinc-300">
            Upload a `.csv` or `.xlsx` file above to inspect schema columns,
            render charts, and generate a downloadable `cleaned.xlsx` workbook.
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
