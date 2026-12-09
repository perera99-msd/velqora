"""VELQORA Telemetry package (Trust Zone 3).

Thread/async-safe Prometheus metrics registry, distributed trace propagation,
and alert dispatching with automatic secret redaction.
"""

from .alerts import Alert, AlertDispatcher
from .context import (
    TRACEPARENT_HEADER,
    TRACESTATE_HEADER,
    X_REQUEST_ID_ALT,
    X_REQUEST_ID_HEADER,
    TraceContext,
    TraceContextManager,
    bind_request_trace_context,
    extract_trace_context_from_headers,
    get_current_trace_context,
    reset_request_trace_context,
)
from .metrics import (
    REGISTRY,
    MetricsRegistry,
    measure_ttft,
)

__all__ = [
    "Alert",
    "AlertDispatcher",
    "MetricsRegistry",
    "REGISTRY",
    "TRACEPARENT_HEADER",
    "TRACESTATE_HEADER",
    "TraceContext",
    "TraceContextManager",
    "X_REQUEST_ID_ALT",
    "X_REQUEST_ID_HEADER",
    "bind_request_trace_context",
    "extract_trace_context_from_headers",
    "get_current_trace_context",
    "measure_ttft",
    "reset_request_trace_context",
]
