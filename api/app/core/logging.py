"""Global secret-redacting structured JSON logging, Uvicorn config, and Sentry hook."""

from __future__ import annotations

import json
import logging
import time
import traceback
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from ..telemetry.context import (
    bind_request_trace_context,
    extract_trace_context_from_headers,
    reset_request_trace_context,
)
from .redaction import (
    REDACTED_PLACEHOLDER,
    redact_headers,
    redact_string,
    redact_value,
    scrub_sentry_event,
)

# Backwards-compatible aliases used by existing callers/tests.
redact_secrets = redact_string
scrub_mapping = redact_value


def sentry_before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any]:
    """Sentry before_send hook ensuring zero key material or frame locals leave the host."""
    return scrub_sentry_event(event, hint)


def format_exception_without_locals(exc_info: Any) -> str:
    """Format an exception traceback with capture_locals=False and full secret redaction."""
    if not exc_info or exc_info is True:
        return ""
    exc_type, exc_value, exc_tb = exc_info
    if exc_type is None or exc_value is None:
        return ""
    te = traceback.TracebackException(
        exc_type,
        exc_value,
        exc_tb,
        capture_locals=False,
    )
    rendered = "".join(te.format())
    return redact_string(rendered)


class RedactingJsonFormatter(logging.Formatter):
    """Structured JSON formatter applying global secret redaction with show_locals=False."""

    show_locals: bool = False

    def formatException(self, ei: Any) -> str:
        return format_exception_without_locals(ei)

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_string(record.getMessage()),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    """Structured HTTP request logger that NEVER logs request/response bodies or secrets."""

    _logger = logging.getLogger("velqora.api.access")

    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        raw_req_id = request.headers.get("x-request-id", "")
        mgr = extract_trace_context_from_headers(request.headers)
        trace_ctx = mgr.to_context()
        ctx_token = bind_request_trace_context(trace_ctx)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        finally:
            reset_request_trace_context(ctx_token)
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        safe_path = redact_string(request.url.path)
        req_id = redact_string(raw_req_id) if raw_req_id else (trace_ctx.request_id or "")
        response.headers["X-Request-Id"] = req_id
        response.headers["traceparent"] = trace_ctx.to_traceparent()
        self._logger.info(
            "http_request method=%s path=%s status=%d latency_ms=%.2f request_id=%s trace_id=%s",
            request.method,
            safe_path,
            response.status_code,
            elapsed_ms,
            req_id,
            trace_ctx.trace_id,
        )
        return response


def build_uvicorn_log_config(level: str = "INFO") -> dict[str, Any]:
    """Return a Uvicorn dictConfig that formats default & access logs via RedactingJsonFormatter."""
    lvl = level.upper()
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "redacting_json": {
                "()": "app.core.logging.RedactingJsonFormatter",
            }
        },
        "handlers": {
            "default": {
                "class": "logging.StreamHandler",
                "formatter": "redacting_json",
                "stream": "ext://sys.stderr",
            },
            "access": {
                "class": "logging.StreamHandler",
                "formatter": "redacting_json",
                "stream": "ext://sys.stdout",
            },
        },
        "loggers": {
            "uvicorn": {"handlers": ["default"], "level": lvl, "propagate": False},
            "uvicorn.error": {"handlers": ["default"], "level": lvl, "propagate": False},
            "uvicorn.access": {"handlers": ["access"], "level": lvl, "propagate": False},
        },
    }


def configure_logging(level: str = "INFO") -> None:
    """Configure root and Uvicorn loggers with secret-redacting JSON formatting."""
    lvl = level.upper()
    formatter = RedactingJsonFormatter()
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(lvl)

    for uv_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(uv_name)
        uv_logger.handlers.clear()
        uv_handler = logging.StreamHandler()
        uv_handler.setFormatter(formatter)
        uv_logger.addHandler(uv_handler)
        uv_logger.setLevel(lvl)
        uv_logger.propagate = False


__all__ = [
    "REDACTED_PLACEHOLDER",
    "RedactingJsonFormatter",
    "RequestLoggingMiddleware",
    "build_uvicorn_log_config",
    "configure_logging",
    "format_exception_without_locals",
    "redact_headers",
    "redact_secrets",
    "redact_string",
    "redact_value",
    "scrub_mapping",
    "sentry_before_send",
]
