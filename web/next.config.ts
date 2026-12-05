import type { NextConfig } from "next";

const artifactOrigin = process.env.NEXT_PUBLIC_ARTIFACT_ORIGIN ?? "https://usercontent.velqora.invalid";

/**
 * Zone 1 Edge Security Headers & CSP Baseline.
 * Note: AI-generated HTML/React artifacts NEVER execute on this origin;
 * they are isolated to `usercontent.<domain>` inside a restricted iframe.
 */
const securityHeaders = [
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

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: securityHeaders,
      },
    ];
  },
};

export default nextConfig;
