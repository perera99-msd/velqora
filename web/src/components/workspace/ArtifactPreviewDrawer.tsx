"use client";

import * as React from "react";
import {
  AlertTriangle,
  Check,
  Code2,
  Copy,
  Eye,
  RefreshCw,
  ShieldCheck,
  X,
} from "lucide-react";
import {
  detectArtifactKind,
  getArtifactOrigin,
  isTrustedArtifactMessageEvent,
  type ArtifactKind,
  type RenderArtifactMessage,
} from "@/lib/artifacts/security";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

export interface ActiveArtifactPayload {
  artifactId: string;
  title: string;
  language: string;
  kind: ArtifactKind;
  code: string;
}

const KIND_LABELS: Record<ArtifactKind, string> = {
  html: "HTML",
  react: "React",
  mermaid: "Mermaid",
};

export function buildArtifactPayload(params: {
  language: string;
  content: string;
  title?: string;
}): ActiveArtifactPayload {
  const kind = detectArtifactKind(params.language);
  const id =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `art-${Date.now()}-${Math.random().toString(16).slice(2, 8)}`;
  return {
    artifactId: id,
    title: params.title ?? `${KIND_LABELS[kind]} Artifact Preview`,
    language: params.language,
    kind,
    code: params.content,
  };
}

export function ArtifactPreviewDrawer({
  artifact,
  theme = "dark",
  artifactOrigin = getArtifactOrigin(),
  onClose,
}: {
  artifact: ActiveArtifactPayload | null;
  theme?: "light" | "dark";
  artifactOrigin?: string;
  onClose: () => void;
}) {
  const [viewMode, setViewMode] = React.useState<"preview" | "source">(
    "preview"
  );
  const [reloadNonce, setReloadNonce] = React.useState(0);
  const [frameReady, setFrameReady] = React.useState(false);
  const [frameHeight, setFrameHeight] = React.useState(360);
  const [runtimeError, setRuntimeError] = React.useState<string | null>(null);
  const [copied, setCopied] = React.useState(false);

  const iframeRef = React.useRef<HTMLIFrameElement | null>(null);

  const sendPayloadToFrame = React.useCallback(() => {
    if (!artifact || !iframeRef.current?.contentWindow) {
      return;
    }
    const msg: RenderArtifactMessage = {
      type: "velqora:render-artifact",
      artifactId: artifact.artifactId,
      kind: artifact.kind,
      code: artifact.code,
      theme,
    };
    // Sandboxed iframe (`sandbox="allow-scripts"`, zero `allow-same-origin`) executes in an
    // opaque "null" origin; payload contains strictly untrusted artifact code (zero secrets/tokens).
    iframeRef.current.contentWindow.postMessage(msg, "*");
  }, [artifact, theme]);

  React.useEffect(() => {
    if (!artifact) {
      return;
    }
    const onMessage = (event: MessageEvent) => {
      if (
        !isTrustedArtifactMessageEvent(
          event,
          iframeRef.current?.contentWindow ?? null,
          artifactOrigin
        )
      ) {
        return;
      }
      const data = event.data as Record<string, unknown> | null;
      if (!data || typeof data !== "object") {
        return;
      }
      if (data.type === "velqora:artifact-ready") {
        setFrameReady(true);
        setRuntimeError(null);
        sendPayloadToFrame();
      } else if (
        data.type === "velqora:artifact-resized" &&
        typeof data.height === "number"
      ) {
        setFrameHeight(Math.max(240, Math.min(900, Math.ceil(data.height))));
      } else if (
        data.type === "velqora:artifact-error" &&
        typeof data.message === "string"
      ) {
        setRuntimeError(data.message);
      }
    };

    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [artifact, artifactOrigin, sendPayloadToFrame]);

  React.useEffect(() => {
    if (frameReady && viewMode === "preview") {
      setRuntimeError(null);
      sendPayloadToFrame();
    }
  }, [frameReady, viewMode, sendPayloadToFrame]);

  if (!artifact) {
    return null;
  }

  const handleReload = () => {
    setFrameReady(false);
    setRuntimeError(null);
    setReloadNonce((prev) => prev + 1);
  };

  const handleCopy = async () => {
    try {
      if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(artifact.code);
      }
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  return (
    <aside
      role="region"
      aria-label="Isolated Artifact Preview Drawer"
      data-testid="artifact-preview-drawer"
      className="fixed inset-0 z-50 flex flex-col bg-white p-4 shadow-2xl dark:bg-zinc-900 lg:static lg:inset-auto lg:z-auto lg:rounded-xl lg:border lg:border-zinc-200 lg:shadow-none dark:lg:border-zinc-800"
    >
      <div
        data-testid="artifact-preview-hook"
        className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200 pb-3 dark:border-zinc-800"
      >
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="default">{KIND_LABELS[artifact.kind]}</Badge>
            <Badge variant="success">
              <ShieldCheck className="mr-1 h-3 w-3" aria-hidden="true" />
              Isolated Sandbox
            </Badge>
            <span className="font-mono text-[10px] text-zinc-500 dark:text-zinc-400">
              {artifact.language}
            </span>
          </div>
          <h3 className="truncate text-sm font-semibold text-zinc-950 dark:text-zinc-50">
            {artifact.title}
          </h3>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          <div
            role="group"
            aria-label="Artifact view mode"
            className="inline-flex rounded-md border border-zinc-200 bg-zinc-100 p-0.5 dark:border-zinc-700 dark:bg-zinc-950"
          >
            <button
              type="button"
              aria-pressed={viewMode === "preview"}
              onClick={() => setViewMode("preview")}
              className={
                viewMode === "preview"
                  ? "inline-flex items-center gap-1 rounded bg-emerald-700 px-2 py-1 text-xs font-medium text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:bg-emerald-500 dark:text-zinc-950"
                  : "inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-zinc-700 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-300 dark:hover:bg-zinc-800"
              }
            >
              <Eye className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Preview</span>
            </button>
            <button
              type="button"
              aria-pressed={viewMode === "source"}
              onClick={() => setViewMode("source")}
              className={
                viewMode === "source"
                  ? "inline-flex items-center gap-1 rounded bg-emerald-700 px-2 py-1 text-xs font-medium text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:bg-emerald-500 dark:text-zinc-950"
                  : "inline-flex items-center gap-1 rounded px-2 py-1 text-xs text-zinc-700 hover:bg-zinc-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-600 dark:text-zinc-300 dark:hover:bg-zinc-800"
              }
            >
              <Code2 className="h-3.5 w-3.5" aria-hidden="true" />
              <span>Source</span>
            </button>
          </div>

          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={handleReload}
            aria-label="Reload artifact sandbox"
          >
            <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
            <span className="sr-only sm:not-sr-only">Reload</span>
          </Button>

          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => void handleCopy()}
            aria-label={copied ? "Copied artifact code" : "Copy artifact code"}
          >
            {copied ? (
              <>
                <Check className="h-3.5 w-3.5 text-emerald-600" aria-hidden="true" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <Copy className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Copy Code</span>
              </>
            )}
          </Button>

          <Button
            type="button"
            size="sm"
            variant="ghost"
            onClick={onClose}
            aria-label="Close artifact preview drawer"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </Button>
        </div>
      </div>

      {runtimeError && (
        <div
          role="alert"
          data-testid="artifact-drawer-error"
          className="mt-3 flex items-start gap-2 rounded-lg border border-red-300 bg-red-50 px-3 py-2 text-xs text-red-950 dark:border-red-900 dark:bg-red-950/60 dark:text-red-200"
        >
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span className="font-mono">{runtimeError}</span>
        </div>
      )}

      <div className="mt-3 flex-1 overflow-y-auto">
        {viewMode === "preview" ? (
          <iframe
            key={`${artifactOrigin}-${reloadNonce}`}
            ref={iframeRef}
            src={`${artifactOrigin}/artifact-viewer`}
            title={`Isolated artifact preview: ${artifact.title}`}
            sandbox="allow-scripts"
            referrerPolicy="no-referrer"
            data-testid="artifact-sandbox-iframe"
            style={{ height: `${frameHeight}px` }}
            className="w-full rounded-lg border border-zinc-200 bg-white dark:border-zinc-800 dark:bg-zinc-950"
          />
        ) : (
          <pre
            data-testid="artifact-source-code"
            className="overflow-x-auto rounded-lg border border-zinc-200 bg-zinc-950 p-3 font-mono text-xs leading-relaxed text-zinc-100 dark:border-zinc-800"
          >
            <code>{artifact.code}</code>
          </pre>
        )}
      </div>

      <p className="mt-2 text-[11px] text-zinc-600 dark:text-zinc-400">
        Trust Zone 2: rendered on isolated origin{" "}
        <code className="font-mono">{artifactOrigin}</code> with{" "}
        <code className="font-mono">sandbox=&quot;allow-scripts&quot;</code> and{" "}
        <code className="font-mono">connect-src &apos;none&apos;</code>.
      </p>
    </aside>
  );
}
