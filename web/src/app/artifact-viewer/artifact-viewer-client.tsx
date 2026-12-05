"use client";

import * as React from "react";
import { compileReactArtifact } from "@/lib/artifacts/jsx-runtime";
import { renderMermaidToSvg } from "@/lib/artifacts/mermaid-renderer";
import {
  getAppOrigin,
  isTrustedAppOrigin,
  parseRenderArtifactMessage,
  type ArtifactOutboundMessage,
  type RenderArtifactMessage,
} from "@/lib/artifacts/security";

class ArtifactErrorBoundary extends React.Component<
  {
    artifactId: string;
    onError: (message: string) => void;
    children: React.ReactNode;
  },
  { errorMessage: string | null }
> {
  constructor(props: {
    artifactId: string;
    onError: (message: string) => void;
    children: React.ReactNode;
  }) {
    super(props);
    this.state = { errorMessage: null };
  }

  static getDerivedStateFromError(error: unknown): { errorMessage: string } {
    return {
      errorMessage:
        error instanceof Error ? error.message : "Artifact rendering failed.",
    };
  }

  componentDidCatch(error: unknown): void {
    const msg =
      error instanceof Error ? error.message : "Artifact rendering failed.";
    this.props.onError(msg);
  }

  componentDidUpdate(prevProps: { artifactId: string }): void {
    if (prevProps.artifactId !== this.props.artifactId && this.state.errorMessage) {
      this.setState({ errorMessage: null });
    }
  }

  render(): React.ReactNode {
    if (this.state.errorMessage) {
      return (
        <div
          role="alert"
          data-testid="artifact-runtime-error"
          className="rounded-lg border border-red-400 bg-red-50 p-3 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
        >
          <p className="font-semibold">Artifact Runtime Error</p>
          <p className="mt-1 font-mono">{this.state.errorMessage}</p>
        </div>
      );
    }
    return this.props.children;
  }
}

function HtmlArtifactStage({
  code,
  onRuntimeError,
}: {
  code: string;
  onRuntimeError: (msg: string) => void;
}) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);

  React.useEffect(() => {
    const container = containerRef.current;
    if (!container) {
      return;
    }
    container.innerHTML = code;

    // Execute inline <script> tags cleanly inside this sandboxed frame (no external src)
    const scripts = Array.from(container.querySelectorAll("script"));
    for (const oldScript of scripts) {
      if (oldScript.src) {
        oldScript.remove();
        continue;
      }
      const scriptText = oldScript.textContent ?? "";
      oldScript.remove();
      if (!scriptText.trim()) {
        continue;
      }
      try {
        const fn = new Function(scriptText);
        fn();
      } catch (err) {
        onRuntimeError(
          err instanceof Error ? err.message : "HTML artifact script failed."
        );
      }
    }
  }, [code, onRuntimeError]);

  return (
    <div
      ref={containerRef}
      data-testid="artifact-html-root"
      className="min-h-[120px]"
    />
  );
}

export function ArtifactViewerClient({
  trustedAppOrigin = getAppOrigin(),
}: {
  trustedAppOrigin?: string;
}) {
  const [payload, setPayload] = React.useState<RenderArtifactMessage | null>(
    null
  );
  const [renderError, setRenderError] = React.useState<string | null>(null);
  const rootRef = React.useRef<HTMLDivElement | null>(null);

  const postToParent = React.useCallback(
    (msg: ArtifactOutboundMessage) => {
      if (typeof window === "undefined" || window.parent === window) {
        return;
      }
      try {
        window.parent.postMessage(msg, trustedAppOrigin);
      } catch {
        // Ignore if parent origin is unavailable in standalone view
      }
    },
    [trustedAppOrigin]
  );

  // Signal readiness to trusted parent window on mount
  React.useEffect(() => {
    postToParent({ type: "velqora:artifact-ready" });
  }, [postToParent]);

  // Listen strictly for validated `velqora:render-artifact` messages from trustedAppOrigin
  React.useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (!isTrustedAppOrigin(event.origin, trustedAppOrigin)) {
        return;
      }
      const parsed = parseRenderArtifactMessage(event.data);
      if (!parsed) {
        return;
      }
      setRenderError(null);
      setPayload(parsed);
    };

    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [trustedAppOrigin]);

  // Report dynamic height changes back to parent drawer
  React.useEffect(() => {
    if (!payload || !rootRef.current) {
      return;
    }
    const reportHeight = () => {
      const h = Math.max(
        160,
        Math.ceil(rootRef.current?.scrollHeight ?? 240) + 16
      );
      postToParent({
        type: "velqora:artifact-resized",
        artifactId: payload.artifactId,
        height: h,
      });
    };
    reportHeight();
    if (typeof ResizeObserver === "undefined") {
      return;
    }
    const observer = new ResizeObserver(reportHeight);
    observer.observe(rootRef.current);
    return () => observer.disconnect();
  }, [payload, postToParent]);

  const compiled = React.useMemo(() => {
    if (!payload) {
      return { reactComp: null, mermaidSvg: null, compileError: null };
    }
    try {
      if (payload.kind === "react") {
        return {
          reactComp: compileReactArtifact(payload.code),
          mermaidSvg: null,
          compileError: null,
        };
      }
      if (payload.kind === "mermaid") {
        return {
          reactComp: null,
          mermaidSvg: renderMermaidToSvg(payload.code, payload.theme),
          compileError: null,
        };
      }
      return { reactComp: null, mermaidSvg: null, compileError: null };
    } catch (err) {
      return {
        reactComp: null,
        mermaidSvg: null,
        compileError:
          err instanceof Error ? err.message : "Failed to compile artifact.",
      };
    }
  }, [payload]);

  React.useEffect(() => {
    if (compiled.compileError && payload) {
      postToParent({
        type: "velqora:artifact-error",
        artifactId: payload.artifactId,
        message: compiled.compileError,
      });
    }
  }, [compiled.compileError, payload, postToParent]);

  const handleRuntimeError = React.useCallback(
    (msg: string) => {
      setRenderError(msg);
      if (payload) {
        postToParent({
          type: "velqora:artifact-error",
          artifactId: payload.artifactId,
          message: msg,
        });
      }
    },
    [payload, postToParent]
  );

  const isDark = payload?.theme === "dark";
  const ReactComponent = compiled.reactComp;
  const activeError = compiled.compileError ?? renderError;

  return (
    <div
      ref={rootRef}
      data-testid="artifact-viewer-root"
      className={
        isDark
          ? "min-h-screen bg-zinc-950 p-4 text-zinc-100"
          : "min-h-screen bg-white p-4 text-zinc-950"
      }
    >
      {!payload ? (
        <p
          role="status"
          data-testid="artifact-viewer-waiting"
          className="text-xs text-zinc-500"
        >
          Isolated VELQORA Artifact Sandbox ready. Waiting for artifact payload...
        </p>
      ) : activeError ? (
        <div
          role="alert"
          data-testid="artifact-runtime-error"
          className="rounded-lg border border-red-400 bg-red-50 p-3 text-xs text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200"
        >
          <p className="font-semibold">Artifact Preview Error</p>
          <p className="mt-1 font-mono">{activeError}</p>
        </div>
      ) : (
        <ArtifactErrorBoundary
          artifactId={payload.artifactId}
          onError={handleRuntimeError}
        >
          {payload.kind === "html" && (
            <HtmlArtifactStage
              code={payload.code}
              onRuntimeError={handleRuntimeError}
            />
          )}
          {payload.kind === "react" && ReactComponent && (
            <div data-testid="artifact-react-root">
              <ReactComponent />
            </div>
          )}
          {payload.kind === "mermaid" && compiled.mermaidSvg && (
            <div
              data-testid="artifact-mermaid-root"
              className="overflow-x-auto"
              dangerouslySetInnerHTML={{ __html: compiled.mermaidSvg }}
            />
          )}
        </ArtifactErrorBoundary>
      )}
    </div>
  );
}
