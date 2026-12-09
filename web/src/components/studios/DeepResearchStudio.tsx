"use client";

import * as React from "react";
import {
  AlertCircle,
  BookOpen,
  FileText,
  Loader2,
  Search,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Upload,
} from "lucide-react";
import { ApiError } from "@/lib/api/client";
import {
  powerAgentsClient,
  type PowerAgentsApiClient,
  type RagDocumentSummary,
  type RagQueryMode,
  type RagQueryResponse,
} from "@/lib/power-agents";
import type { MediaScanStatus } from "@/lib/studios";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

const MAX_DOC_BYTES = 20 * 1024 * 1024;
const ALLOWED_DOC_EXT = /\.(pdf|docx|txt|md)$/i;

const STARTER_RESEARCH_PROMPTS = [
  "Summarize the core findings and cite exact page numbers",
  "Extract key quantitative metrics, assumptions, and open risks",
  "Compare methodology and conclusions across selected documents",
] as const;

export function DeepResearchStudio({
  client = powerAgentsClient,
  pollIntervalMs = 1000,
  initialDocuments,
  skipInitialFetch = false,
}: {
  client?: PowerAgentsApiClient;
  pollIntervalMs?: number;
  initialDocuments?: RagDocumentSummary[];
  skipInitialFetch?: boolean;
}) {
  const [documents, setDocuments] = React.useState<RagDocumentSummary[]>(
    initialDocuments ?? []
  );
  const [selectedDocIds, setSelectedDocIds] = React.useState<string[]>(() =>
    (initialDocuments ?? []).map((d) => d.document_id)
  );
  const [loadingDocs, setLoadingDocs] = React.useState(!skipInitialFetch);

  // Ingestion state
  const [uploadStage, setUploadStage] = React.useState<
    "idle" | "scanning" | "indexing" | "ready" | "blocked"
  >("idle");
  const [scanStatus, setScanStatus] = React.useState<MediaScanStatus | null>(null);
  const [ingestError, setIngestError] = React.useState<string | null>(null);

  // Query state
  const [query, setQuery] = React.useState("");
  const [mode, setMode] = React.useState<RagQueryMode>("synthesis");
  const [topK, setTopK] = React.useState(6);
  const [querying, setQuerying] = React.useState(false);
  const [queryError, setQueryError] = React.useState<string | null>(null);
  const [result, setResult] = React.useState<RagQueryResponse | null>(null);
  const [activeCitationIdx, setActiveCitationIdx] = React.useState<number | null>(
    null
  );

  React.useEffect(() => {
    if (skipInitialFetch) return;
    let mounted = true;
    setLoadingDocs(true);
    client
      .listResearchDocuments()
      .then((res) => {
        if (!mounted) return;
        setDocuments(res.documents);
        setSelectedDocIds(res.documents.map((d) => d.document_id));
      })
      .catch(() => {
        // Empty list fallback when unauthenticated or initial load fails
      })
      .finally(() => {
        if (mounted) setLoadingDocs(false);
      });
    return () => {
      mounted = false;
    };
  }, [client, skipInitialFetch]);

  // Automatically fall back to synthesis mode if < 2 docs are selected
  React.useEffect(() => {
    if (selectedDocIds.length < 2 && mode === "compare") {
      setMode("synthesis");
    }
  }, [selectedDocIds.length, mode]);

  const handleFileUpload = async (
    event: React.ChangeEvent<HTMLInputElement>
  ) => {
    const file = event.target.files?.[0] ?? null;
    event.target.value = "";
    if (!file) return;

    setIngestError(null);
    if (!ALLOWED_DOC_EXT.test(file.name)) {
      setIngestError("Unsupported file format. Upload a PDF, DOCX, or TXT file.");
      return;
    }
    if (file.size > MAX_DOC_BYTES) {
      setIngestError("Document exceeds the 20 MB upload size limit.");
      return;
    }

    setUploadStage("scanning");
    setScanStatus("pending_scan");

    try {
      const { asset, finalStatus } = await client.uploadAndPollCleanMedia(file, {
        pollIntervalMs,
        onScanStatus: (st) => setScanStatus(st),
      });

      if (finalStatus === "infected" || finalStatus === "scan_failed") {
        setUploadStage("blocked");
        setIngestError(
          "Blocked: Malware detected during ClamAV verification. Upload was deleted."
        );
        return;
      }

      if (finalStatus !== "clean") {
        setUploadStage("idle");
        setIngestError("ClamAV scan is still pending. Please retry shortly.");
        return;
      }

      setUploadStage("indexing");
      const indexed = await client.ingestResearchDocument({
        asset_id: asset.asset_id,
        title: file.name,
      });
      setDocuments((prev) => [indexed, ...prev]);
      setSelectedDocIds((prev) =>
        prev.includes(indexed.document_id)
          ? prev
          : [indexed.document_id, ...prev]
      );
      setUploadStage("ready");
    } catch (err) {
      setUploadStage("idle");
      setIngestError(
        err instanceof ApiError
          ? err.message
          : "Document ingestion failed. Check your connected embedding keys."
      );
    }
  };

  const handleToggleDoc = (docId: string) => {
    setSelectedDocIds((prev) =>
      prev.includes(docId) ? prev.filter((id) => id !== docId) : [...prev, docId]
    );
  };

  const handleDeleteDoc = async (docId: string) => {
    try {
      await client.deleteResearchDocument(docId);
      setDocuments((prev) => prev.filter((d) => d.document_id !== docId));
      setSelectedDocIds((prev) => prev.filter((id) => id !== docId));
    } catch (err) {
      setIngestError(
        err instanceof ApiError ? err.message : "Unable to delete document."
      );
    }
  };

  const handleRunQuery = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!query.trim()) return;
    setQuerying(true);
    setQueryError(null);
    setActiveCitationIdx(null);

    try {
      const res = await client.queryResearchDocuments({
        query: query.trim(),
        document_ids: selectedDocIds.length > 0 ? selectedDocIds : null,
        mode,
        top_k: topK,
      });
      setResult(res);
      if (res.citations.length > 0) {
        setActiveCitationIdx(res.citations[0].citation_index);
      }
    } catch (err) {
      setQueryError(
        err instanceof ApiError
          ? err.message
          : "Deep Research query failed. Please try again."
      );
    } finally {
      setQuerying(false);
    }
  };

  const canCompare = selectedDocIds.length >= 2;

  return (
    <div className="space-y-6" data-testid="deep-research-studio">
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <BookOpen
                className="h-5 w-5 text-emerald-700 dark:text-emerald-400"
                aria-hidden="true"
              />
              <CardTitle>Deep Research &amp; Document (RAG) Agent</CardTitle>
            </div>
            <Badge variant="success">
              Tenant-Isolated pgvector • FORCE RLS • Page Citations
            </Badge>
          </div>
          <CardDescription>
            Index PDF, DOCX, and TXT documents behind ClamAV verification and run
            page-cited synthesis or multi-document comparisons.
          </CardDescription>
        </CardHeader>

        <CardContent className="grid gap-6 lg:grid-cols-12">
          {/* Document Library Panel */}
          <section
            aria-label="Document Library"
            className="space-y-4 lg:col-span-5"
          >
            <div className="rounded-xl border-2 border-dashed border-zinc-300 bg-zinc-50/70 p-4 text-center dark:border-zinc-700 dark:bg-zinc-950/60">
              <Upload
                className="mx-auto h-5 w-5 text-zinc-500 dark:text-zinc-400"
                aria-hidden="true"
              />
              <label
                htmlFor="rag-doc-upload-input"
                className="mt-1.5 block cursor-pointer text-xs font-semibold text-zinc-900 dark:text-zinc-100"
              >
                Upload PDF, DOCX, or TXT (up to 20 MB)
              </label>
              <input
                id="rag-doc-upload-input"
                data-testid="rag-file-input"
                type="file"
                accept=".pdf,.docx,.txt,.md,application/pdf,text/plain"
                onChange={(e) => void handleFileUpload(e)}
                disabled={uploadStage === "scanning" || uploadStage === "indexing"}
                className="mt-2 w-full text-xs text-zinc-700 file:mr-2 file:rounded-md file:border-0 file:bg-emerald-700 file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-white hover:file:bg-emerald-800 dark:text-zinc-300 dark:file:bg-emerald-500 dark:file:text-zinc-950"
              />
            </div>

            <div
              role="status"
              aria-live="polite"
              data-testid="rag-upload-status"
              className="flex flex-wrap items-center gap-2 text-xs"
            >
              {uploadStage === "scanning" || scanStatus === "pending_scan" ? (
                <Badge variant="warning">
                  <Loader2 className="mr-1 h-3 w-3 animate-spin" aria-hidden="true" />
                  Scanning file...
                </Badge>
              ) : null}
              {uploadStage === "indexing" ? (
                <Badge variant="warning">
                  <Loader2 className="mr-1 h-3 w-3 animate-spin" aria-hidden="true" />
                  Indexing pages...
                </Badge>
              ) : null}
              {uploadStage === "ready" ? (
                <Badge variant="success">
                  <ShieldCheck className="mr-1 h-3 w-3" aria-hidden="true" />
                  Ready
                </Badge>
              ) : null}
              {uploadStage === "blocked" ? (
                <Badge variant="destructive">
                  <ShieldAlert className="mr-1 h-3 w-3" aria-hidden="true" />
                  Blocked: Malware detected
                </Badge>
              ) : null}
            </div>

            {ingestError ? (
              <div
                role="alert"
                className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
              >
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{ingestError}</span>
              </div>
            ) : null}

            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-semibold text-zinc-800 dark:text-zinc-200">
                <span>Indexed Documents ({documents.length})</span>
                <span>{selectedDocIds.length} selected</span>
              </div>

              {loadingDocs ? (
                <div className="space-y-2" aria-live="polite">
                  <div className="h-12 animate-pulse rounded-lg bg-zinc-100 dark:bg-zinc-800" />
                  <div className="h-12 animate-pulse rounded-lg bg-zinc-100 dark:bg-zinc-800" />
                </div>
              ) : documents.length === 0 ? (
                <p
                  data-testid="rag-docs-empty"
                  className="rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-xs text-zinc-600 dark:border-zinc-800 dark:bg-zinc-950 dark:text-zinc-400"
                >
                  No indexed documents yet. Upload a PDF, DOCX, or TXT above to
                  enable grounded citations.
                </p>
              ) : (
                <ul className="space-y-2" data-testid="rag-document-list">
                  {documents.map((doc) => {
                    const checked = selectedDocIds.includes(doc.document_id);
                    return (
                      <li
                        key={doc.document_id}
                        data-testid={`rag-doc-${doc.document_id}`}
                        className="flex items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-2 text-xs dark:border-zinc-800 dark:bg-zinc-950"
                      >
                        <label className="flex min-w-0 flex-1 cursor-pointer items-start gap-2">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => handleToggleDoc(doc.document_id)}
                            aria-label={`Select ${doc.title}`}
                            className="mt-0.5 h-4 w-4 rounded border-zinc-400 text-emerald-700 focus:ring-emerald-600"
                          />
                          <span className="min-w-0 flex-1">
                            <span className="flex items-center gap-1.5 font-semibold text-zinc-900 dark:text-zinc-100">
                              <FileText
                                className="h-3.5 w-3.5 shrink-0 text-emerald-700 dark:text-emerald-400"
                                aria-hidden="true"
                              />
                              <span className="truncate">{doc.title}</span>
                            </span>
                            <span className="block text-[11px] text-zinc-600 dark:text-zinc-400">
                              {doc.page_count}p • {doc.chunk_count} chunks •{" "}
                              {doc.embedding_provider}
                            </span>
                          </span>
                        </label>
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          aria-label={`Delete ${doc.title}`}
                          onClick={() => void handleDeleteDoc(doc.document_id)}
                        >
                          <Trash2
                            className="h-3.5 w-3.5 text-red-700 dark:text-red-400"
                            aria-hidden="true"
                          />
                        </Button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          </section>

          {/* Query & Mode Controls + Cited Synthesis */}
          <section
            aria-label="Research Query and Synthesis"
            className="space-y-4 lg:col-span-7"
          >
            <form onSubmit={(e) => void handleRunQuery(e)} className="space-y-3">
              <div>
                <label
                  htmlFor="rag-query-input"
                  className="block text-xs font-semibold text-zinc-800 dark:text-zinc-200"
                >
                  Research Question
                </label>
                <textarea
                  id="rag-query-input"
                  rows={3}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Ask a specific question across your selected documents..."
                  className="mt-1.5 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-950 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100 dark:placeholder:text-zinc-400"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div
                    role="group"
                    aria-label="Research query mode"
                    className="inline-flex rounded-lg border border-zinc-200 p-0.5 dark:border-zinc-800"
                  >
                    <Button
                      type="button"
                      size="sm"
                      variant={mode === "synthesis" ? "primary" : "ghost"}
                      aria-pressed={mode === "synthesis"}
                      onClick={() => setMode("synthesis")}
                    >
                      Synthesis
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant={mode === "compare" ? "primary" : "ghost"}
                      aria-pressed={mode === "compare"}
                      disabled={!canCompare}
                      title={
                        canCompare
                          ? "Compare selected documents"
                          : "Select at least 2 documents to compare"
                      }
                      onClick={() => setMode("compare")}
                      data-testid="rag-mode-compare-btn"
                    >
                      Compare Documents
                    </Button>
                  </div>

                  <div className="flex items-center gap-1.5">
                    <label
                      htmlFor="rag-topk-select"
                      className="text-xs font-medium text-zinc-700 dark:text-zinc-300"
                    >
                      Top-K
                    </label>
                    <select
                      id="rag-topk-select"
                      value={topK}
                      onChange={(e) => setTopK(Number(e.target.value))}
                      className="rounded-md border border-zinc-300 bg-white px-2 py-1 text-xs text-zinc-950 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100"
                    >
                      <option value={4}>4</option>
                      <option value={6}>6</option>
                      <option value={10}>10</option>
                      <option value={15}>15</option>
                    </select>
                  </div>
                </div>

                <Button
                  type="submit"
                  disabled={querying || !query.trim()}
                  data-testid="run-rag-query-btn"
                >
                  {querying ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <Search className="h-4 w-4" aria-hidden="true" />
                  )}
                  <span>{querying ? "Synthesizing..." : "Run Research"}</span>
                </Button>
              </div>
            </form>

            {queryError ? (
              <div
                role="alert"
                className="flex items-center gap-2 rounded-lg border border-red-300 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
              >
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{queryError}</span>
              </div>
            ) : null}

            {querying ? (
              <div
                data-testid="rag-query-loading"
                aria-live="polite"
                className="space-y-3 rounded-xl border border-zinc-200 p-4 dark:border-zinc-800"
              >
                <div className="h-4 w-2/3 animate-pulse rounded bg-zinc-200 dark:bg-zinc-800" />
                <div className="h-4 w-full animate-pulse rounded bg-zinc-200 dark:bg-zinc-800" />
                <div className="h-4 w-4/5 animate-pulse rounded bg-zinc-200 dark:bg-zinc-800" />
              </div>
            ) : result ? (
              <div className="space-y-4" data-testid="rag-query-result">
                <Card>
                  <CardHeader className="pb-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <CardTitle className="text-sm">
                        {result.mode === "compare"
                          ? "Multi-Document Comparison"
                          : "Page-Cited Synthesis"}
                      </CardTitle>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {result.routing_meta.synthesis_provider ? (
                          <Badge variant="default">
                            {result.routing_meta.synthesis_provider}
                          </Badge>
                        ) : null}
                        {result.routing_meta.provider_terms?.ui_badge ? (
                          <Badge variant="warning">
                            {result.routing_meta.provider_terms.ui_badge}
                          </Badge>
                        ) : null}
                      </div>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-4">
                    <p className="whitespace-pre-wrap text-sm leading-relaxed text-zinc-800 dark:text-zinc-200">
                      {result.answer}
                    </p>

                    {result.citations.length > 0 ? (
                      <div className="space-y-2">
                        <p className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                          Grounded Citations ({result.citations.length})
                        </p>
                        <div className="flex flex-wrap gap-1.5">
                          {result.citations.map((cit) => {
                            const selected =
                              activeCitationIdx === cit.citation_index;
                            return (
                              <button
                                key={cit.citation_index}
                                type="button"
                                data-testid={`citation-pill-${cit.citation_index}`}
                                aria-expanded={selected}
                                onClick={() =>
                                  setActiveCitationIdx(
                                    selected ? null : cit.citation_index
                                  )
                                }
                                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 ${
                                  selected
                                    ? "border-emerald-700 bg-emerald-700 text-white dark:border-emerald-500 dark:bg-emerald-500 dark:text-zinc-950"
                                    : "border-zinc-300 bg-zinc-50 text-zinc-800 hover:bg-zinc-100 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200"
                                }`}
                              >
                                <span>
                                  [{cit.citation_index}] {cit.document_title} · p.{" "}
                                  {cit.page_number}
                                </span>
                              </button>
                            );
                          })}
                        </div>

                        {result.citations
                          .filter((c) => c.citation_index === activeCitationIdx)
                          .map((cit) => (
                            <div
                              key={cit.citation_index}
                              data-testid="active-citation-excerpt"
                              className="rounded-lg border border-emerald-300 bg-emerald-50/70 p-3 text-xs text-emerald-950 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-100"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2 font-semibold">
                                <span>
                                  [{cit.citation_index}] {cit.document_title} — Page{" "}
                                  {cit.page_number}
                                  {cit.section_heading
                                    ? ` (${cit.section_heading})`
                                    : ""}
                                </span>
                                <span>
                                  Score: {cit.similarity_score.toFixed(2)}
                                </span>
                              </div>
                              <p className="mt-1.5 leading-relaxed">
                                &ldquo;{cit.excerpt}&rdquo;
                              </p>
                            </div>
                          ))}
                      </div>
                    ) : null}
                  </CardContent>
                </Card>

                {result.comparison_matrix &&
                result.comparison_matrix.documents.length > 0 ? (
                  <Card data-testid="rag-comparison-table">
                    <CardHeader className="pb-2">
                      <CardTitle className="text-sm">
                        Document Comparison Matrix (
                        {result.comparison_matrix.document_count} Documents)
                      </CardTitle>
                    </CardHeader>
                    <CardContent className="overflow-x-auto">
                      <table className="w-full border-collapse text-left text-xs">
                        <thead>
                          <tr className="border-b border-zinc-200 text-zinc-700 dark:border-zinc-800 dark:text-zinc-300">
                            <th scope="col" className="py-2 pr-3 font-semibold">
                              Document
                            </th>
                            <th scope="col" className="px-3 py-2 font-semibold">
                              Pages
                            </th>
                            <th scope="col" className="px-3 py-2 font-semibold">
                              Refs
                            </th>
                            <th scope="col" className="py-2 pl-3 font-semibold">
                              Key Evidence Excerpt
                            </th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-zinc-200 dark:divide-zinc-800">
                          {result.comparison_matrix.documents.map((row) => (
                            <tr key={row.document_id}>
                              <td className="py-2.5 pr-3 font-semibold text-zinc-900 dark:text-zinc-100">
                                {row.document_title}
                              </td>
                              <td className="px-3 py-2.5 text-zinc-700 dark:text-zinc-300">
                                {row.matched_pages.map((p) => `p. ${p}`).join(", ")}
                              </td>
                              <td className="px-3 py-2.5 text-zinc-700 dark:text-zinc-300">
                                {row.citation_indices
                                  .map((i) => `[${i}]`)
                                  .join(" ")}
                              </td>
                              <td className="py-2.5 pl-3 text-zinc-700 dark:text-zinc-300">
                                {row.key_excerpt}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </CardContent>
                  </Card>
                ) : null}
              </div>
            ) : (
              <Card data-testid="rag-empty-state">
                <CardContent className="space-y-3 py-6 text-center">
                  <p className="text-sm text-zinc-700 dark:text-zinc-300">
                    Select documents on the left and try a starter research prompt:
                  </p>
                  <div className="flex flex-wrap justify-center gap-2">
                    {STARTER_RESEARCH_PROMPTS.map((chip) => (
                      <Button
                        key={chip}
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={() => setQuery(chip)}
                      >
                        {chip}
                      </Button>
                    ))}
                  </div>
                </CardContent>
              </Card>
            )}
          </section>
        </CardContent>
      </Card>
    </div>
  );
}
