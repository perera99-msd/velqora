"""Distributed trace propagation context for VELQORA Core Gateway (Trust Zone 3).

Propagates ``X-Request-ID`` and W3C ``traceparent`` headers from the API gateway
into ``BrokerClient`` outbound requests to the Key Broker (Zone 4) and into
structured JSON logs. All trace context values are non-sensitive structural
metadata — never API keys, virtual keys, or user identifiers.
"""

from __future__ import annotations

import contextvars
import re
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..core.redaction import redact_string

TRACEPARENT_HEADER = "traceparent"
TRACESTATE_HEADER = "tracestate"
X_REQUEST_ID_HEADER = "x-request-id"
X_REQUEST_ID_ALT = "X-Request-Id"

_W3C_TRACEPARENT_RE = re.compile(r"^([0-9a-f]{2})-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})$")

_current_trace_ctx: contextvars.ContextVar[TraceContext | None] = contextvars.ContextVar(
    "velqora_trace_context",
    default=None,
)


@dataclass(frozen=True)
class TraceContext:
    """Immutable distributed trace context carried across service boundaries."""

    trace_id: str
    span_id: str
    trace_flags: str = "01"
    version: str = "00"
    request_id: str | None = None
    tracestate: str | None = None

    def to_traceparent(self) -> str:
        """Render W3C traceparent header value: version-trace-id-span-id-trace-flags."""
        return f"{self.version}-{self.trace_id}-{self.span_id}-{self.trace_flags}"

    def child_span(self) -> TraceContext:
        """Mint a child span preserving trace_id and request_id with a fresh 16-hex span_id."""
        return TraceContext(
            trace_id=self.trace_id,
            span_id=secrets.token_hex(8),
            trace_flags=self.trace_flags,
            version=self.version,
            request_id=self.request_id,
            tracestate=self.tracestate,
        )

    def to_headers(self) -> dict[str, str]:
        """Return HTTP headers for outbound BrokerClient requests (zero secrets)."""
        headers: dict[str, str] = {
            TRACEPARENT_HEADER: self.to_traceparent(),
        }
        if self.request_id:
            headers[X_REQUEST_ID_ALT] = self.request_id
        if self.tracestate:
            headers[TRACESTATE_HEADER] = self.tracestate
        return headers

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict for structured log emission."""
        out: dict[str, Any] = {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "trace_flags": self.trace_flags,
            "version": self.version,
        }
        if self.request_id:
            out["request_id"] = self.request_id
        if self.tracestate:
            out["tracestate"] = self.tracestate
        return out


@dataclass
class TraceContextManager:
    """Mutable trace context holder for the current request lifecycle."""

    _trace_id: str | None = None
    _span_id: str | None = None
    _trace_flags: str = "01"
    _version: str = "00"
    _request_id: str | None = None
    _tracestate: str | None = None

    def set_request_id(self, request_id: str | None) -> None:
        if request_id:
            cleaned = redact_string(request_id.strip())[:128]
            if cleaned and "[REDACTED]" not in cleaned:
                self._request_id = cleaned

    def set_traceparent(self, traceparent: str | None) -> None:
        """Parse & validate W3C traceparent header: version-trace-id-span-id-trace-flags."""
        if not traceparent:
            return
        match = _W3C_TRACEPARENT_RE.match(traceparent.strip().lower())
        if not match:
            return
        ver, tid, sid, flags = match.groups()
        if tid == "0" * 32 or sid == "0" * 16:
            return
        self._version = ver
        self._trace_id = tid
        self._span_id = sid
        self._trace_flags = flags

    def set_tracestate(self, tracestate: str | None) -> None:
        if tracestate:
            cleaned = redact_string(tracestate.strip())[:256]
            if cleaned and "[REDACTED]" not in cleaned:
                self._tracestate = cleaned

    def generate_request_id(self) -> str:
        """Generate and store a request ID if none is set, returning it."""
        if not self._request_id:
            self._request_id = str(uuid.uuid4())
        return self._request_id

    def to_context(self) -> TraceContext:
        """Produce an immutable :class:`TraceContext` from current mutable state."""
        trace_id = self._trace_id or secrets.token_hex(16)
        span_id = self._span_id or secrets.token_hex(8)
        request_id = self._request_id or str(uuid.uuid4())
        return TraceContext(
            trace_id=trace_id,
            span_id=span_id,
            trace_flags=self._trace_flags,
            version=self._version,
            request_id=request_id,
            tracestate=self._tracestate,
        )


def extract_trace_context_from_headers(headers: Mapping[str, str]) -> TraceContextManager:
    """Build a :class:`TraceContextManager` from inbound HTTP headers."""
    lowered = {k.lower(): v for k, v in headers.items()}
    mgr = TraceContextManager()
    mgr.set_request_id(lowered.get(X_REQUEST_ID_HEADER))
    mgr.set_traceparent(lowered.get(TRACEPARENT_HEADER))
    mgr.set_tracestate(lowered.get(TRACESTATE_HEADER))
    return mgr


def bind_request_trace_context(ctx: TraceContext) -> contextvars.Token[TraceContext | None]:
    """Bind immutable TraceContext to the active async request task."""
    return _current_trace_ctx.set(ctx)


def reset_request_trace_context(token: contextvars.Token[TraceContext | None]) -> None:
    """Restore previous TraceContext after HTTP request finishes."""
    _current_trace_ctx.reset(token)


def get_current_trace_context() -> TraceContext | None:
    """Return TraceContext bound to the active async task, if any."""
    return _current_trace_ctx.get()


__all__ = [
    "TRACEPARENT_HEADER",
    "TRACESTATE_HEADER",
    "TraceContext",
    "TraceContextManager",
    "X_REQUEST_ID_ALT",
    "X_REQUEST_ID_HEADER",
    "bind_request_trace_context",
    "extract_trace_context_from_headers",
    "get_current_trace_context",
    "reset_request_trace_context",
]
