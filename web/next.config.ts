import type { NextConfig } from "next";

const appOrigin =
  process.env.NEXT_PUBLIC_APP_ORIGIN ?? "http://localhost:3000";
const artifactOrigin =
  process.env.NEXT_PUBLIC_ARTIFACT_ORIGIN ?? "http://127.0.0.1:3001";

/**
 * Zone 1 Edge Security Headers & CSP Baseline.
 * Note: AI-generated HTML/React/Mermaid artifacts NEVER execute on this origin;
 * they are isolated to `usercontent.<domain>` (or dedicated local artifact origin)
 * inside a `sandbox="allow-scripts"` iframe.
 */
const mainAppSecurityHeaders = [
  { key: "Strict-Transport-Security", value: "max-age=63072000; includeSubDomains; preload" },
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "X-Frame-Options", value: "DENY" },
  { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(self), geolocation=()" },
  {
    key: "Content-Security-Policy",
    value: [
      "default-src 'self'",
      "script-src 'self' https://challenges.cloudflare.com",
      "style-src 'self'",
      "img-src 'self' data: blob:",
      `frame-src ${artifactOrigin} https://challenges.cloudflare.com`,
      "frame-ancestors 'none'",
      "object-src 'none'",
      "base-uri 'self'",
      "form-action 'self'",
    ].join("; "),
  },
];

const artifactViewerHeaders = [
  { key: "X-Content-Type-Options", value: "nosniff" },
  { key: "Referrer-Policy", value: "no-referrer" },
  { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=(), payment=(), usb=()" },
  {
    key: "Content-Security-Policy",
    value: [
      "default-src 'none'",
      `script-src 'self' ${artifactOrigin} 'unsafe-inline' 'unsafe-eval'`,
      `style-src 'self' ${artifactOrigin} 'unsafe-inline'`,
      "img-src data: blob:",
      `font-src 'self' ${artifactOrigin} data:`,
      "connect-src 'none'",
      "form-action 'none'",
      "base-uri 'none'",
      "object-src 'none'",
      `frame-ancestors ${appOrigin}`,
    ].join("; "),
  },
];

const nextConfig: NextConfig = {
  distDir: process.env.NEXT_DIST_DIR || ".next",
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/.well-known/security.txt",
        headers: [
          { key: "Content-Type", value: "text/plain; charset=utf-8" },
          { key: "Cache-Control", value: "public, max-age=3600" },
          { key: "X-Content-Type-Options", value: "nosniff" },
        ],
      },
      {
        source: "/artifact-viewer/:path*",
        headers: artifactViewerHeaders,
      },
      {
        source: "/artifact-viewer",
        headers: artifactViewerHeaders,
      },
      {
        source: "/((?!artifact-viewer).*)",
        headers: mainAppSecurityHeaders,
      },
    ];
  },
};

export default nextConfig;
