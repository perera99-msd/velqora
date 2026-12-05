import { NextResponse, type NextRequest } from "next/server";
import {
  buildArtifactSecurityHeaders,
  getAppOrigin,
  getArtifactOrigin,
  isArtifactHostRequest,
} from "@/lib/artifacts/security";

const apiBaseUrl =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

function buildNonce(): string {
  const raw = crypto.randomUUID().replace(/-/g, "");
  return btoa(raw);
}

export function buildCspHeader(nonce: string): string {
  const isDev = process.env.NODE_ENV === "development";
  const artifactOrigin = getArtifactOrigin();
  const scriptSrc = [
    "'self'",
    `'nonce-${nonce}'`,
    "'strict-dynamic'",
    "https://challenges.cloudflare.com",
    ...(isDev ? ["'unsafe-eval'"] : []),
  ].join(" ");

  return [
    "default-src 'self'",
    `script-src ${scriptSrc}`,
    `style-src 'self' 'nonce-${nonce}'`,
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    `connect-src 'self' ${apiBaseUrl} https://challenges.cloudflare.com`,
    `frame-src ${artifactOrigin} https://challenges.cloudflare.com`,
    "frame-ancestors 'none'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
  ].join("; ");
}

export function middleware(request: NextRequest) {
  const appOrigin = getAppOrigin();
  const artifactOrigin = getArtifactOrigin();
  const pathname = request.nextUrl.pathname;
  const isArtifactPath =
    pathname === "/artifact-viewer" ||
    pathname.startsWith("/artifact-viewer/");
  const isArtifactHost = isArtifactHostRequest(
    request.headers.get("host"),
    artifactOrigin,
    appOrigin
  );

  // Trust Zone 2 isolation: prevent the separate artifact origin from serving main app routes
  if (isArtifactHost && !isArtifactPath) {
    return new NextResponse("Not Found", {
      status: 404,
      headers: {
        "Content-Type": "text/plain; charset=utf-8",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
      },
    });
  }

  // Trust Zone 2 hardened headers for /artifact-viewer (connect-src 'none', frame-ancestors <appOrigin>)
  if (isArtifactPath) {
    const artifactHeaders = buildArtifactSecurityHeaders({
      appOrigin,
      artifactOrigin,
    });
    const response = NextResponse.next();
    for (const [key, value] of Object.entries(artifactHeaders)) {
      response.headers.set(key, value);
    }
    response.headers.delete("X-Frame-Options");
    return response;
  }

  // Trust Zone 1 main web app headers
  const nonce = buildNonce();
  const csp = buildCspHeader(nonce);

  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);

  const response = NextResponse.next({
    request: {
      headers: requestHeaders,
    },
  });

  response.headers.set("Content-Security-Policy", csp);
  response.headers.set(
    "Strict-Transport-Security",
    "max-age=63072000; includeSubDomains; preload"
  );
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  response.headers.set(
    "Permissions-Policy",
    "camera=(), microphone=(self), geolocation=()"
  );

  return response;
}

export const config = {
  matcher: [
    {
      source: "/((?!_next/static|_next/image|favicon.ico).*)",
      missing: [
        { type: "header", key: "next-router-prefetch" },
        { type: "header", key: "purpose", value: "prefetch" },
      ],
    },
  ],
};
