"""Security headers, Origin/Referer verification, and signed double-submit CSRF middleware."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from .csrf import verify_csrf_token
from .redaction import redact_string

STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Unconditionally CSRF-exempt Virtual Developer Gateway prefixes (Sprint 6)
CSRF_EXEMPT_PREFIXES = ("/v1/virtual/",)

# Public pre-auth entrypoints that still require Origin/Referer validation,
# but do not require a pre-existing session CSRF cookie when unauthenticated
PRE_AUTH_CSRF_PATHS = frozenset(
    {
        "/v1/auth/signup",
        "/v1/auth/verify-email",
        "/v1/auth/login",
        "/v1/auth/password-reset/request",
        "/v1/auth/password-reset/confirm",
        "/v1/auth/passkeys/authenticate/options",
        "/v1/auth/passkeys/authenticate/verify",
    }
)

STRICT_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


def _extract_request_origin(request: Request) -> str | None:
    origin = request.headers.get("origin")
    if origin:
        return origin.strip().rstrip("/")
    referer = request.headers.get("referer")
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


class SecurityHeadersAndCsrfMiddleware(BaseHTTPMiddleware):
    """Applies strict security headers and enforces Origin/Referer + double-submit CSRF."""

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        cfg = getattr(request.app.state, "cfg", None)
        if cfg is not None and request.method in STATE_CHANGING_METHODS:
            path = request.url.path
            has_session_cookie = bool(request.cookies.get(cfg.session_cookie_name))
            auth_header = request.headers.get("authorization", "")
            is_virtual_gateway_call = (
                path == "/v1/chat/completions"
                and not has_session_cookie
                and auth_header.startswith(("Bearer uah_", "Bearer vq_"))
            )
            if not path.startswith(CSRF_EXEMPT_PREFIXES) and not is_virtual_gateway_call:
                req_origin = _extract_request_origin(request)
                if req_origin is None or req_origin not in cfg.allowed_origins:
                    return JSONResponse(
                        status_code=403,
                        content={
                            "error": {
                                "code": "CSRF_ORIGIN_MISMATCH",
                                "message": "Forbidden origin",
                                "request_id": redact_string(
                                    request.headers.get("x-request-id", "")
                                ),
                            }
                        },
                    )

                if has_session_cookie or path not in PRE_AUTH_CSRF_PATHS:
                    cookie_csrf = request.cookies.get(cfg.csrf_cookie_name)
                    header_csrf = request.headers.get("x-csrf-token")
                    csrf_ok = verify_csrf_token(
                        cookie_token=cookie_csrf,
                        header_token=header_csrf,
                        secret=cfg.resolve_csrf_secret(),
                    )
                    if not csrf_ok:
                        return JSONResponse(
                            status_code=403,
                            content={
                                "error": {
                                    "code": "CSRF_TOKEN_INVALID",
                                    "message": "Invalid or missing CSRF token",
                                    "request_id": redact_string(
                                        request.headers.get("x-request-id", "")
                                    ),
                                }
                            },
                        )

        response = await call_next(request)
        response.headers["Content-Security-Policy"] = STRICT_CSP
        response.headers["Strict-Transport-Security"] = (
            "max-age=63072000; includeSubDomains; preload"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        return response
