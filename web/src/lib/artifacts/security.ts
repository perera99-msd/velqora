/**
 * Trust Zone 2 — Untrusted Artifact Origin (`usercontent.<domain>`) Security Contract.
 *
 * Enforces:
 * - Separate origin between main web app (`NEXT_PUBLIC_APP_ORIGIN`) and artifact viewer
 *   (`NEXT_PUBLIC_ARTIFACT_ORIGIN`).
 * - Hardened artifact CSP (`connect-src 'none'`, `form-action 'none'`, `base-uri 'none'`,
 *   `object-src 'none'`, `frame-ancestors <APP_ORIGIN>`).
 * - Strict `postMessage` origin & source validation (never transmitting API keys or session tokens).
 */

export type ArtifactKind = "html" | "react" | "mermaid";

export interface RenderArtifactMessage {
  type: "velqora:render-artifact";
  artifactId: string;
  kind: ArtifactKind;
  code: string;
  theme: "light" | "dark";
}

export interface ArtifactReadyMessage {
  type: "velqora:artifact-ready";
}

export interface ArtifactResizedMessage {
  type: "velqora:artifact-resized";
  artifactId: string;
  height: number;
}

export interface ArtifactErrorMessage {
  type: "velqora:artifact-error";
  artifactId: string;
  message: string;
}

export type ArtifactOutboundMessage =
  | ArtifactReadyMessage
  | ArtifactResizedMessage
  | ArtifactErrorMessage;

export const DEFAULT_APP_ORIGIN = "http://localhost:3000";
export const DEFAULT_ARTIFACT_ORIGIN = "http://127.0.0.1:3001";

export function normalizeOrigin(raw: string | undefined, fallback: string): string {
  const candidate = (raw ?? "").trim();
  if (!candidate) {
    return fallback;
  }
  try {
    return new URL(candidate).origin;
  } catch {
    return fallback;
  }
}

export function getAppOrigin(): string {
  return normalizeOrigin(process.env.NEXT_PUBLIC_APP_ORIGIN, DEFAULT_APP_ORIGIN);
}

export function getArtifactOrigin(): string {
  return normalizeOrigin(
    process.env.NEXT_PUBLIC_ARTIFACT_ORIGIN,
    DEFAULT_ARTIFACT_ORIGIN
  );
}

export function detectArtifactKind(language: string): ArtifactKind {
  const norm = language.trim().toLowerCase();
  if (norm === "mermaid") {
    return "mermaid";
  }
  if (norm === "jsx" || norm === "tsx" || norm === "react") {
    return "react";
  }
  return "html";
}

export function isArtifactHostRequest(
  hostHeader: string | null,
  artifactOrigin: string,
  appOrigin: string
): boolean {
  if (!hostHeader) {
    return false;
  }
  try {
    const artHost = new URL(artifactOrigin).host.toLowerCase();
    const appHost = new URL(appOrigin).host.toLowerCase();
    if (artHost === appHost) {
      return false;
    }
    return hostHeader.trim().toLowerCase() === artHost;
  } catch {
    return false;
  }
}

export function buildArtifactCspHeader(params?: {
  appOrigin?: string;
  artifactOrigin?: string;
}): string {
  const appOrig = normalizeOrigin(params?.appOrigin, getAppOrigin());
  const artOrig = normalizeOrigin(params?.artifactOrigin, getArtifactOrigin());

  return [
    "default-src 'none'",
    `script-src 'self' ${artOrig} 'unsafe-inline' 'unsafe-eval'`,
    `style-src 'self' ${artOrig} 'unsafe-inline'`,
    "img-src data: blob:",
    `font-src 'self' ${artOrig} data:`,
    "connect-src 'none'",
    "form-action 'none'",
    "base-uri 'none'",
    "object-src 'none'",
    `frame-ancestors ${appOrig}`,
  ].join("; ");
}

export function buildArtifactSecurityHeaders(params?: {
  appOrigin?: string;
  artifactOrigin?: string;
}): Record<string, string> {
  return {
    "Content-Security-Policy": buildArtifactCspHeader(params),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy":
      "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
  };
}

/**
 * Inside `/artifact-viewer` (Trust Zone 2): strictly verify that incoming
 * `velqora:render-artifact` messages originate from the trusted main app origin.
 */
export function isTrustedAppOrigin(
  eventOrigin: string,
  trustedAppOrigin: string
): boolean {
  if (!eventOrigin || eventOrigin === "null") {
    return false;
  }
  return eventOrigin === normalizeOrigin(trustedAppOrigin, DEFAULT_APP_ORIGIN);
}

/**
 * Inside the main app (`ArtifactPreviewDrawer`, Trust Zone 1): verify that
 * `velqora:artifact-ready` / `resized` / `error` messages come specifically
 * from our sandboxed iframe window (which has opaque `"null"` origin under
 * `sandbox="allow-scripts"` without `allow-same-origin`).
 */
export function isTrustedArtifactMessageEvent(
  event: { origin: string; source: unknown },
  iframeWindow: Window | null,
  artifactOrigin: string
): boolean {
  if (!iframeWindow || event.source !== iframeWindow) {
    return false;
  }
  return (
    event.origin === "null" ||
    event.origin === normalizeOrigin(artifactOrigin, DEFAULT_ARTIFACT_ORIGIN)
  );
}

export function parseRenderArtifactMessage(
  data: unknown
): RenderArtifactMessage | null {
  if (!data || typeof data !== "object") {
    return null;
  }
  const obj = data as Record<string, unknown>;
  if (obj.type !== "velqora:render-artifact") {
    return null;
  }
  if (
    typeof obj.artifactId !== "string" ||
    obj.artifactId.length === 0 ||
    typeof obj.code !== "string"
  ) {
    return null;
  }
  const kind = obj.kind;
  if (kind !== "html" && kind !== "react" && kind !== "mermaid") {
    return null;
  }
  const theme = obj.theme === "light" ? "light" : "dark";
  return {
    type: "velqora:render-artifact",
    artifactId: obj.artifactId,
    kind,
    code: obj.code,
    theme,
  };
}
