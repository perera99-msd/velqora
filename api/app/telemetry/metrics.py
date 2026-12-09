"""Thread/async-safe Prometheus metrics registry for VELQORA Core Gateway (Trust Zone 3).

Exports Prometheus text format (``GET /metrics``) and JSON snapshots
(``GET /v1/ops/telemetry``). All metric labels contain zero secrets — provider IDs,
agent modes, and reason strings only.
"""

from __future__ import annotations

import math
import re
import threading
import time
from collections import deque
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from ..core.redaction import redact_string

TTFT_BUCKETS_MS: tuple[float, ...] = (50, 100, 200, 400, 800, 1500, 3000, 5000, 10000)
TOKENS_PER_SEC_BUCKETS: tuple[float, ...] = (5, 10, 25, 50, 100, 200, 400, 800, 1600)

_SAFE_LABEL_RE = re.compile(r"[^a-zA-Z0-9_.:/-]")
_UAH_INLINE_RE = re.compile(r"uah_[A-Za-z0-9_-]+")


def _sanitize_label(raw: str, *, fallback: str = "unknown") -> str:
    """Scrub any secret/email pattern and restrict label chars to safe Prometheus tokens."""
    if not raw:
        return fallback
    scrubbed = _UAH_INLINE_RE.sub("", redact_string(raw.strip()))
    if "[REDACTED]" in scrubbed or "@" in scrubbed:
        return fallback
    cleaned = _SAFE_LABEL_RE.sub("_", scrubbed)[:64].strip("_")
    return cleaned or fallback


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(sorted_vals[low], 2)
    weight = rank - low
    return round(sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight, 2)


class _Counter:
    """Thread-safe counter with labeled dimensions."""

    def __init__(self, name: str, label_names: tuple[str, ...]) -> None:
        self._name = name
        self._label_names = label_names
        self._values: dict[tuple[str, ...], int] = {}
        self._lock = threading.Lock()

    def inc(self, *, labels: dict[str, str] | None = None, amount: int = 1) -> None:
        key = self._key(labels)
        with self._lock:
            self._values[key] = self._values.get(key, 0) + amount

    def snapshot(self) -> dict[tuple[str, ...], int]:
        with self._lock:
            return dict(self._values)

    def clear(self) -> None:
        with self._lock:
            self._values.clear()

    def _key(self, labels: dict[str, str] | None) -> tuple[str, ...]:
        src = labels or {}
        return tuple(_sanitize_label(src.get(ln, "")) for ln in self._label_names)


class _Gauge:
    """Thread-safe gauge with labeled dimensions."""

    def __init__(self, name: str, label_names: tuple[str, ...]) -> None:
        self._name = name
        self._label_names = label_names
        self._values: dict[tuple[str, ...], float] = {}
        self._lock = threading.Lock()

    def set(self, value: float, *, labels: dict[str, str] | None = None) -> None:
        key = self._key(labels)
        with self._lock:
            self._values[key] = float(value)

    def snapshot(self) -> dict[tuple[str, ...], float]:
        with self._lock:
            return dict(self._values)

    def clear(self) -> None:
        with self._lock:
            self._values.clear()

    def _key(self, labels: dict[str, str] | None) -> tuple[str, ...]:
        src = labels or {}
        return tuple(_sanitize_label(src.get(ln, "")) for ln in self._label_names)


class _Histogram:
    """Thread-safe histogram with labeled dimensions, buckets, and percentiles."""

    def __init__(
        self,
        name: str,
        label_names: tuple[str, ...],
        buckets: tuple[float, ...],
    ) -> None:
        self._name = name
        self._label_names = label_names
        self._buckets = buckets
        self._counts: dict[tuple[str, ...], list[int]] = {}
        self._inf_overflow: dict[tuple[str, ...], int] = {}
        self._sums: dict[tuple[str, ...], float] = {}
        self._samples: dict[tuple[str, ...], deque[float]] = {}
        self._lock = threading.Lock()

    def observe(self, value: float, *, labels: dict[str, str] | None = None) -> None:
        key = self._key(labels)
        clamped = max(0.0, float(value))
        with self._lock:
            bucket_counts = self._counts.setdefault(key, [0] * len(self._buckets))
            for i, b in enumerate(self._buckets):
                if clamped <= b:
                    bucket_counts[i] += 1
                    break
            else:
                self._inf_overflow[key] = self._inf_overflow.get(key, 0) + 1
            self._sums[key] = self._sums.get(key, 0.0) + clamped
            self._samples.setdefault(key, deque(maxlen=2048)).append(clamped)

    def snapshot(self) -> dict[tuple[str, ...], dict[str, Any]]:
        with self._lock:
            out: dict[tuple[str, ...], dict[str, Any]] = {}
            for key, counts in self._counts.items():
                overflow = self._inf_overflow.get(key, 0)
                total_count = sum(counts) + overflow
                sorted_samples = sorted(self._samples.get(key, ()))
                out[key] = {
                    "count": total_count,
                    "sum": round(self._sums.get(key, 0.0), 3),
                    "p50": _percentile(sorted_samples, 50.0),
                    "p95": _percentile(sorted_samples, 95.0),
                    "buckets": list(counts),
                    "overflow": overflow,
                }
            return out

    def all_samples(self) -> list[float]:
        with self._lock:
            merged: list[float] = []
            for q in self._samples.values():
                merged.extend(q)
            return sorted(merged)

    def clear(self) -> None:
        with self._lock:
            self._counts.clear()
            self._inf_overflow.clear()
            self._sums.clear()
            self._samples.clear()

    def _key(self, labels: dict[str, str] | None) -> tuple[str, ...]:
        src = labels or {}
        return tuple(_sanitize_label(src.get(ln, "")) for ln in self._label_names)


class MetricsRegistry:
    """Thread/async-safe Prometheus metrics registry (zero secrets or PII)."""

    def __init__(self) -> None:
        self.ttft_ms = _Histogram(
            "velqora_ttft_ms",
            ("provider_id", "agent_mode"),
            TTFT_BUCKETS_MS,
        )
        self.tokens_per_sec = _Histogram(
            "velqora_tokens_per_sec",
            ("provider_id",),
            TOKENS_PER_SEC_BUCKETS,
        )
        self.requests_total = _Counter(
            "velqora_requests_total",
            ("provider_id", "agent_mode"),
        )
        self.failover_total = _Counter(
            "velqora_failover_total",
            ("from_provider", "reason"),
        )
        self.failover_rate = _Gauge(
            "velqora_failover_rate",
            ("from_provider", "reason"),
        )
        self.provider_429_total = _Counter(
            "velqora_provider_429_total",
            ("provider_id",),
        )
        self.key_broker_decrypt_total = _Counter(
            "velqora_key_broker_decrypt_total",
            ("service",),
        )
        self._stream_lock = threading.Lock()
        self._active_sse_streams = 0

    def reset(self) -> None:
        """Reset all metric series (used by isolated unit/soak tests)."""
        self.ttft_ms.clear()
        self.tokens_per_sec.clear()
        self.requests_total.clear()
        self.failover_total.clear()
        self.failover_rate.clear()
        self.provider_429_total.clear()
        self.key_broker_decrypt_total.clear()
        with self._stream_lock:
            self._active_sse_streams = 0

    # -- active SSE streams gauge -------------------------------------------

    def inc_active_streams(self) -> int:
        with self._stream_lock:
            self._active_sse_streams += 1
            return self._active_sse_streams

    def dec_active_streams(self) -> int:
        with self._stream_lock:
            self._active_sse_streams = max(0, self._active_sse_streams - 1)
            return self._active_sse_streams

    @property
    def active_sse_streams(self) -> int:
        with self._stream_lock:
            return self._active_sse_streams

    # -- counters -----------------------------------------------------------

    def inc_request(self, *, provider_id: str, agent_mode: str = "general") -> None:
        self.requests_total.inc(labels={"provider_id": provider_id, "agent_mode": agent_mode})
        self._recompute_failover_rates()

    def inc_failover(self, *, from_provider: str, reason: str) -> None:
        self.failover_total.inc(labels={"from_provider": from_provider, "reason": reason})
        self._recompute_failover_rates()

    def inc_provider_429(self, *, provider_id: str) -> None:
        self.provider_429_total.inc(labels={"provider_id": provider_id})

    def inc_key_broker_decrypt(self, *, service: str) -> None:
        self.key_broker_decrypt_total.inc(labels={"service": service})

    def _recompute_failover_rates(self) -> None:
        total_reqs = sum(self.requests_total.snapshot().values())
        fo_snap = self.failover_total.snapshot()
        total_events = max(1, total_reqs + sum(fo_snap.values()))
        for (prov, reason), cnt in fo_snap.items():
            self.failover_rate.set(
                round(cnt / total_events, 6),
                labels={"from_provider": prov, "reason": reason},
            )

    # -- histograms ---------------------------------------------------------

    def observe_ttft_ms(
        self,
        *,
        provider_id: str,
        agent_mode: str,
        value_ms: float,
    ) -> None:
        self.ttft_ms.observe(
            value_ms,
            labels={"provider_id": provider_id, "agent_mode": agent_mode},
        )

    def observe_tokens_per_sec(
        self,
        *,
        provider_id: str,
        value: float,
    ) -> None:
        self.tokens_per_sec.observe(value, labels={"provider_id": provider_id})

    # -- gauges -------------------------------------------------------------

    def set_failover_rate(self, *, from_provider: str, reason: str, value: float) -> None:
        self.failover_rate.set(
            value,
            labels={"from_provider": from_provider, "reason": reason},
        )

    # -- snapshot / export --------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """Return a JSON-serializable snapshot of all metrics (zero secrets)."""
        all_ttft = self.ttft_ms.all_samples()
        tps_samples = self.tokens_per_sec.all_samples()
        req_total = sum(self.requests_total.snapshot().values())
        fo_snap = self.failover_total.snapshot()
        fo_total = sum(fo_snap.values())
        p429_snap = self.provider_429_total.snapshot()
        decrypt_snap = self.key_broker_decrypt_total.snapshot()
        decrypt_total = sum(decrypt_snap.values())

        rate_429_by_provider: dict[str, dict[str, Any]] = {}
        denom = max(1, req_total + fo_total)
        for (prov,), cnt in p429_snap.items():
            rate_429_by_provider[prov] = {
                "count_429": cnt,
                "rate": round(cnt / denom, 6),
            }

        return {
            "active_sse_streams": self.active_sse_streams,
            "ttft_ms_summary": {
                "count": len(all_ttft),
                "p50_ms": _percentile(all_ttft, 50.0),
                "p95_ms": _percentile(all_ttft, 95.0),
            },
            "tokens_per_sec_summary": {
                "count": len(tps_samples),
                "p50": _percentile(tps_samples, 50.0),
                "avg": round(sum(tps_samples) / len(tps_samples), 2) if tps_samples else 0.0,
            },
            "failover_rate_overall": round(fo_total / max(1, req_total + fo_total), 6)
            if (req_total + fo_total) > 0
            else 0.0,
            "429_rate_by_provider": rate_429_by_provider,
            "key_broker_decrypt_rate": decrypt_total,
            "velqora_ttft_ms": {
                "type": "histogram",
                "buckets_ms": list(TTFT_BUCKETS_MS),
                "by_labels": {self._labels_key(k): v for k, v in self.ttft_ms.snapshot().items()},
            },
            "velqora_tokens_per_sec": {
                "type": "histogram",
                "buckets": list(TOKENS_PER_SEC_BUCKETS),
                "by_labels": {
                    self._labels_key(k): v for k, v in self.tokens_per_sec.snapshot().items()
                },
            },
            "velqora_failover_total": {
                "type": "counter",
                "by_labels": {self._labels_key(k): v for k, v in fo_snap.items()},
            },
            "velqora_failover_rate": {
                "type": "gauge",
                "by_labels": {
                    self._labels_key(k): v for k, v in self.failover_rate.snapshot().items()
                },
            },
            "velqora_provider_429_total": {
                "type": "counter",
                "by_labels": {self._labels_key(k): v for k, v in p429_snap.items()},
            },
            "velqora_key_broker_decrypt_total": {
                "type": "counter",
                "by_labels": {self._labels_key(k): v for k, v in decrypt_snap.items()},
            },
        }

    @staticmethod
    def _labels_key(key: tuple[str, ...]) -> str:
        return ",".join(key)

    def prometheus_text(self) -> str:
        """Render all metrics in valid Prometheus 0.0.4 text exposition format (zero secrets)."""
        lines: list[str] = []

        def _esc(label_value: str) -> str:
            return label_value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

        def _label_str(labels: dict[str, str]) -> str:
            if not labels:
                return ""
            kv = ",".join(f'{k}="{_esc(v)}"' for k, v in labels.items())
            return "{" + kv + "}"

        lines.append("# HELP velqora_active_sse_streams Currently open SSE streaming responses.")
        lines.append("# TYPE velqora_active_sse_streams gauge")
        lines.append(f"velqora_active_sse_streams {self.active_sse_streams}")

        lines.append("# HELP velqora_ttft_ms Time-to-first-token latency in milliseconds.")
        lines.append("# TYPE velqora_ttft_ms histogram")
        for key, snap in sorted(self.ttft_ms.snapshot().items()):
            base_labels: dict[str, str] = {"provider_id": key[0], "agent_mode": key[1]}
            buckets = snap["buckets"]
            cum = 0
            for i, b in enumerate(TTFT_BUCKETS_MS):
                cum += buckets[i]
                b_labels: dict[str, str] = {**base_labels, "le": str(b)}
                lines.append(f"velqora_ttft_ms_bucket{_label_str(b_labels)} {cum}")
            inf_labels: dict[str, str] = {**base_labels, "le": "+Inf"}
            lines.append(f"velqora_ttft_ms_bucket{_label_str(inf_labels)} {snap['count']}")
            ls = _label_str(base_labels)
            lines.append(f"velqora_ttft_ms_sum{ls} {snap['sum']}")
            lines.append(f"velqora_ttft_ms_count{ls} {snap['count']}")

        lines.append("# HELP velqora_tokens_per_sec Generation throughput in tokens per second.")
        lines.append("# TYPE velqora_tokens_per_sec histogram")
        for key, snap in sorted(self.tokens_per_sec.snapshot().items()):
            prov_labels: dict[str, str] = {"provider_id": key[0]}
            buckets = snap["buckets"]
            cum = 0
            for i, b in enumerate(TOKENS_PER_SEC_BUCKETS):
                cum += buckets[i]
                b_labels = {**prov_labels, "le": str(b)}
                lines.append(f"velqora_tokens_per_sec_bucket{_label_str(b_labels)} {cum}")
            inf_labels = {**prov_labels, "le": "+Inf"}
            lines.append(f"velqora_tokens_per_sec_bucket{_label_str(inf_labels)} {snap['count']}")
            ls = _label_str(prov_labels)
            lines.append(f"velqora_tokens_per_sec_sum{ls} {snap['sum']}")
            lines.append(f"velqora_tokens_per_sec_count{ls} {snap['count']}")

        lines.append("# HELP velqora_failover_total Total provider failover hops.")
        lines.append("# TYPE velqora_failover_total counter")
        for key, val in sorted(self.failover_total.snapshot().items()):
            fo_labels: dict[str, str] = {"from_provider": key[0], "reason": key[1]}
            lines.append(f"velqora_failover_total{_label_str(fo_labels)} {val}")

        lines.append("# HELP velqora_failover_rate Failover rate by provider and reason.")
        lines.append("# TYPE velqora_failover_rate gauge")
        for key, val in sorted(self.failover_rate.snapshot().items()):
            fr_labels: dict[str, str] = {"from_provider": key[0], "reason": key[1]}
            lines.append(f"velqora_failover_rate{_label_str(fr_labels)} {val}")

        lines.append("# HELP velqora_provider_429_total Total HTTP 429 responses by provider.")
        lines.append("# TYPE velqora_provider_429_total counter")
        for key, val in sorted(self.provider_429_total.snapshot().items()):
            p429_labels: dict[str, str] = {"provider_id": key[0]}
            lines.append(f"velqora_provider_429_total{_label_str(p429_labels)} {val}")

        lines.append("# HELP velqora_key_broker_decrypt_total Total Key Broker unwrap calls.")
        lines.append("# TYPE velqora_key_broker_decrypt_total counter")
        for key, val in sorted(self.key_broker_decrypt_total.snapshot().items()):
            svc_labels: dict[str, str] = {"service": key[0]}
            lines.append(f"velqora_key_broker_decrypt_total{_label_str(svc_labels)} {val}")

        return "\n".join(lines) + "\n"


@asynccontextmanager
async def measure_ttft(
    registry: MetricsRegistry,
    *,
    provider_id: str,
    agent_mode: str,
) -> AsyncGenerator[None, None]:
    """Async context manager measuring time-to-first-token in milliseconds."""
    start = time.perf_counter()
    try:
        yield
    finally:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        registry.observe_ttft_ms(
            provider_id=provider_id,
            agent_mode=agent_mode,
            value_ms=elapsed_ms,
        )


REGISTRY = MetricsRegistry()
"""Module-level default registry instance used by routes and workers."""

__all__ = [
    "MetricsRegistry",
    "REGISTRY",
    "TOKENS_PER_SEC_BUCKETS",
    "TTFT_BUCKETS_MS",
    "measure_ttft",
]
