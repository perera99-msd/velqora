"use client";

import * as React from "react";
import { Check, Columns2, Copy, Eye, Rows3 } from "lucide-react";

type BlockSegment =
  | { kind: "text"; content: string }
  | { kind: "code"; language: string; content: string };

const PREVIEWABLE_LANGUAGES = new Set([
  "html",
  "htm",
  "svg",
  "mermaid",
  "jsx",
  "tsx",
  "react",
]);

function splitCodeFences(markdown: string): BlockSegment[] {
  const segments: BlockSegment[] = [];
  const fenceRegex = /```([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)```/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = fenceRegex.exec(markdown)) !== null) {
    if (match.index > lastIndex) {
      segments.push({
        kind: "text",
        content: markdown.slice(lastIndex, match.index),
      });
    }
    segments.push({
      kind: "code",
      language: match[1] || "code",
      content: match[2].replace(/\n$/, ""),
    });
    lastIndex = fenceRegex.lastIndex;
  }

  // Handle unclosed fenced code block cleanly during live SSE streaming
  const trailing = markdown.slice(lastIndex);
  const openFenceMatch = trailing.match(/```([a-zA-Z0-9_-]*)\r?\n([\s\S]*)$/);
  if (openFenceMatch && openFenceMatch.index !== undefined) {
    const beforeOpen = trailing.slice(0, openFenceMatch.index);
    if (beforeOpen) {
      segments.push({ kind: "text", content: beforeOpen });
    }
    segments.push({
      kind: "code",
      language: openFenceMatch[1] || "code",
      content: openFenceMatch[2],
    });
  } else if (trailing) {
    segments.push({ kind: "text", content: trailing });
  }

  return segments;
}

function isUnifiedDiffBlock(language: string, content: string): boolean {
  const lang = language.toLowerCase();
  if (lang === "diff" || lang === "patch") {
    return true;
  }
  const lines = content.split(/\r?\n/);
  return (
    lines.some((l) => l.startsWith("@@ ")) ||
    (lines.some((l) => l.startsWith("--- ")) &&
      lines.some((l) => l.startsWith("+++ ")))
  );
}

interface ParsedDiffRow {
  kind: "meta" | "context" | "removed" | "added" | "paired";
  left: string;
  right: string;
  raw: string;
}

function parseDiffRows(content: string): ParsedDiffRow[] {
  const lines = content.split(/\r?\n/);
  const rows: ParsedDiffRow[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (
      line.startsWith("--- ") ||
      line.startsWith("+++ ") ||
      line.startsWith("@@ ") ||
      line.startsWith("diff --git") ||
      line.startsWith("index ")
    ) {
      rows.push({ kind: "meta", left: line, right: line, raw: line });
      i += 1;
      continue;
    }

    if (line.startsWith("-")) {
      const removedBatch: string[] = [];
      while (i < lines.length && lines[i].startsWith("-") && !lines[i].startsWith("--- ")) {
        removedBatch.push(lines[i]);
        i += 1;
      }
      const addedBatch: string[] = [];
      while (i < lines.length && lines[i].startsWith("+") && !lines[i].startsWith("+++ ")) {
        addedBatch.push(lines[i]);
        i += 1;
      }
      const maxLen = Math.max(removedBatch.length, addedBatch.length);
      for (let k = 0; k < maxLen; k += 1) {
        const rem = removedBatch[k] ?? "";
        const add = addedBatch[k] ?? "";
        if (rem && add) {
          rows.push({
            kind: "paired",
            left: rem,
            right: add,
            raw: `${rem}\n${add}`,
          });
        } else if (rem) {
          rows.push({ kind: "removed", left: rem, right: "", raw: rem });
        } else {
          rows.push({ kind: "added", left: "", right: add, raw: add });
        }
      }
      continue;
    }

    if (line.startsWith("+")) {
      rows.push({ kind: "added", left: "", right: line, raw: line });
      i += 1;
      continue;
    }

    rows.push({ kind: "context", left: line, right: line, raw: line });
    i += 1;
  }

  return rows;
}

function renderInlineFormatting(line: string, keyPrefix: string): React.ReactNode[] {
  const nodes: React.ReactNode[] = [];
  const tokenRegex = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let cursor = 0;
  let idx = 0;
  let match: RegExpExecArray | null;

  while ((match = tokenRegex.exec(line)) !== null) {
    if (match.index > cursor) {
      nodes.push(line.slice(cursor, match.index));
    }
    const token = match[0];
    if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={`${keyPrefix}-code-${idx++}`}
          className="rounded bg-zinc-200/80 px-1.5 py-0.5 font-mono text-[0.85em] text-zinc-900 dark:bg-zinc-800 dark:text-zinc-100"
        >
          {token.slice(1, -1)}
        </code>
      );
    } else if (token.startsWith("**") && token.endsWith("**")) {
      nodes.push(
        <strong key={`${keyPrefix}-b-${idx++}`} className="font-semibold">
          {token.slice(2, -2)}
        </strong>
      );
    }
    cursor = tokenRegex.lastIndex;
  }

  if (cursor < line.length) {
    nodes.push(line.slice(cursor));
  }
  return nodes;
}

function TextMarkdownBlock({ content }: { content: string }) {
  const blocks = content.split(/\r?\n\r?\n/).filter((b) => b.trim().length > 0);
  return (
    <div className="space-y-2.5 text-sm leading-relaxed">
      {blocks.map((block, bIdx) => {
        const lines = block.split(/\r?\n/);
        const isBulletList = lines.every((l) => /^\s*[-*]\s+/.test(l));
        if (isBulletList) {
          return (
            <ul key={bIdx} className="list-disc space-y-1 pl-5">
              {lines.map((item, lIdx) => (
                <li key={lIdx}>
                  {renderInlineFormatting(
                    item.replace(/^\s*[-*]\s+/, ""),
                    `${bIdx}-${lIdx}`
                  )}
                </li>
              ))}
            </ul>
          );
        }

        const headingMatch = block.match(/^(#{1,3})\s+(.+)$/);
        if (headingMatch && lines.length === 1) {
          return (
            <p
              key={bIdx}
              className="text-sm font-semibold text-zinc-950 dark:text-zinc-50"
            >
              {renderInlineFormatting(headingMatch[2], `${bIdx}-h`)}
            </p>
          );
        }

        return (
          <p key={bIdx} className="whitespace-pre-wrap">
            {lines.map((line, lIdx) => (
              <React.Fragment key={lIdx}>
                {lIdx > 0 && <br />}
                {renderInlineFormatting(line, `${bIdx}-${lIdx}`)}
              </React.Fragment>
            ))}
          </p>
        );
      })}
    </div>
  );
}

export interface ArtifactPreviewRequest {
  language: string;
  content: string;
}

function CodeFenceBlock({
  language,
  content,
  agentMode,
  onPreviewArtifact,
}: {
  language: string;
  content: string;
  agentMode?: string;
  onPreviewArtifact?: (artifact: ArtifactPreviewRequest) => void;
}) {
  const [copied, setCopied] = React.useState(false);
  const [diffMode, setDiffMode] = React.useState<"unified" | "split">("unified");
  const isDiff = React.useMemo(
    () => isUnifiedDiffBlock(language, content),
    [language, content]
  );
  const diffRows = React.useMemo(
    () => (isDiff ? parseDiffRows(content) : []),
    [isDiff, content]
  );
  const canPreview =
    PREVIEWABLE_LANGUAGES.has(language.toLowerCase()) ||
    (agentMode === "coding" && !isDiff);

  const handleCopy = async () => {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(content);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const unifiedLines = React.useMemo(() => content.split(/\r?\n/), [content]);

  return (
    <div
      data-testid={isDiff ? "coding-diff-viewer" : "code-fence-block"}
      className="my-2 overflow-hidden rounded-lg border border-zinc-200 bg-zinc-950 text-zinc-100 dark:border-zinc-700"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs">
        <span className="font-mono text-zinc-300">
          {isDiff ? `${language} (diff)` : language}
        </span>

        <div className="flex flex-wrap items-center gap-1.5">
          {isDiff && (
            <div
              role="group"
              aria-label="Diff view mode"
              className="inline-flex rounded border border-zinc-700 bg-zinc-950 p-0.5"
            >
              <button
                type="button"
                aria-pressed={diffMode === "unified"}
                onClick={() => setDiffMode("unified")}
                className={
                  diffMode === "unified"
                    ? "inline-flex items-center gap-1 rounded bg-emerald-700 px-2 py-0.5 text-[11px] font-medium text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                    : "inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-zinc-300 hover:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                }
              >
                <Rows3 className="h-3 w-3" aria-hidden="true" />
                <span>Unified</span>
              </button>
              <button
                type="button"
                aria-pressed={diffMode === "split"}
                onClick={() => setDiffMode("split")}
                className={
                  diffMode === "split"
                    ? "inline-flex items-center gap-1 rounded bg-emerald-700 px-2 py-0.5 text-[11px] font-medium text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                    : "inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] text-zinc-300 hover:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                }
              >
                <Columns2 className="h-3 w-3" aria-hidden="true" />
                <span>Side-by-side</span>
              </button>
            </div>
          )}

          {canPreview && onPreviewArtifact && (
            <button
              type="button"
              data-testid="preview-artifact-trigger"
              onClick={() => onPreviewArtifact({ language, content })}
              aria-label={`Preview ${language} artifact`}
              className="inline-flex items-center gap-1 rounded border border-emerald-700/80 bg-emerald-950/60 px-2 py-0.5 text-xs font-medium text-emerald-200 hover:bg-emerald-900/70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Preview Artifact</span>
            </button>
          )}

          <button
            type="button"
            onClick={() => void handleCopy()}
            aria-label={copied ? `Copied ${language} code` : `Copy ${language} code`}
            className="inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-400" aria-hidden="true" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy</span>
              </>
            )}
          </button>
        </div>
      </div>

      {isDiff && diffMode === "split" ? (
        <div
          data-testid="diff-split-grid"
          className="divide-y divide-zinc-900 overflow-x-auto font-mono text-xs leading-relaxed"
        >
          {diffRows.map((row, rIdx) =>
            row.kind === "meta" ? (
              <div
                key={rIdx}
                className="bg-zinc-900/80 px-3 py-1 text-sky-300"
              >
                {row.raw}
              </div>
            ) : (
              <div key={rIdx} className="grid grid-cols-2 divide-x divide-zinc-800">
                <div
                  className={
                    row.kind === "removed" || row.kind === "paired"
                      ? "whitespace-pre-wrap bg-red-950/50 px-3 py-0.5 text-red-200"
                      : "whitespace-pre-wrap px-3 py-0.5 text-zinc-300"
                  }
                >
                  {row.left}
                </div>
                <div
                  className={
                    row.kind === "added" || row.kind === "paired"
                      ? "whitespace-pre-wrap bg-emerald-950/50 px-3 py-0.5 text-emerald-200"
                      : "whitespace-pre-wrap px-3 py-0.5 text-zinc-300"
                  }
                >
                  {row.right}
                </div>
              </div>
            )
          )}
        </div>
      ) : isDiff ? (
        <div
          data-testid="diff-unified-list"
          className="overflow-x-auto p-3 font-mono text-xs leading-relaxed"
        >
          {unifiedLines.map((line, idx) => {
            const isAdd = line.startsWith("+") && !line.startsWith("+++ ");
            const isRem = line.startsWith("-") && !line.startsWith("--- ");
            const isMeta =
              line.startsWith("@@ ") ||
              line.startsWith("--- ") ||
              line.startsWith("+++ ");
            return (
              <div
                key={idx}
                className={
                  isAdd
                    ? "whitespace-pre-wrap bg-emerald-950/50 px-2 text-emerald-200"
                    : isRem
                      ? "whitespace-pre-wrap bg-red-950/50 px-2 text-red-200"
                      : isMeta
                        ? "whitespace-pre-wrap px-2 text-sky-300"
                        : "whitespace-pre-wrap px-2 text-zinc-200"
                }
              >
                {line}
              </div>
            );
          })}
        </div>
      ) : (
        <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed">
          <code>{content}</code>
        </pre>
      )}
    </div>
  );
}

export function MarkdownRenderer({
  content,
  agentMode,
  onPreviewArtifact,
}: {
  content: string;
  agentMode?: string;
  onPreviewArtifact?: (artifact: ArtifactPreviewRequest) => void;
}) {
  const segments = React.useMemo(() => splitCodeFences(content), [content]);
  if (!content) {
    return null;
  }
  return (
    <div className="space-y-2">
      {segments.map((seg, idx) =>
        seg.kind === "code" ? (
          <CodeFenceBlock
            key={idx}
            language={seg.language}
            content={seg.content}
            agentMode={agentMode}
            onPreviewArtifact={onPreviewArtifact}
          />
        ) : (
          <TextMarkdownBlock key={idx} content={seg.content} />
        )
      )}
    </div>
  );
}
