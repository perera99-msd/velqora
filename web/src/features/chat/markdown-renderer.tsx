"use client";

import * as React from "react";
import { Check, Copy } from "lucide-react";

type BlockSegment =
  | { kind: "text"; content: string }
  | { kind: "code"; language: string; content: string };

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

function CodeFenceBlock({ language, content }: { language: string; content: string }) {
  const [copied, setCopied] = React.useState(false);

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

  return (
    <div className="my-2 overflow-hidden rounded-lg border border-zinc-200 bg-zinc-950 text-zinc-100 dark:border-zinc-700">
      <div className="flex items-center justify-between border-b border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs">
        <span className="font-mono text-zinc-300">{language}</span>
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
      <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed">
        <code>{content}</code>
      </pre>
    </div>
  );
}

export function MarkdownRenderer({ content }: { content: string }) {
  const segments = React.useMemo(() => splitCodeFences(content), [content]);
  if (!content) {
    return null;
  }
  return (
    <div className="space-y-2">
      {segments.map((seg, idx) =>
        seg.kind === "code" ? (
          <CodeFenceBlock key={idx} language={seg.language} content={seg.content} />
        ) : (
          <TextMarkdownBlock key={idx} content={seg.content} />
        )
      )}
    </div>
  );
}
