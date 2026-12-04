"""Sliding-window decrypt-rate anomaly detection and AlertSink implementations."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx

logger = logging.getLogger("velqora.key_broker.anomaly")


@dataclass(frozen=True)
class SecurityAlert:
    """Structured anomaly alert (never contains plaintext secrets)."""

    alert_type: Literal["decrypt_rate_user_spike", "decrypt_rate_global_spike"]
    user_id: str | None
    count: int
    threshold: int
    window_seconds: int
    request_id: str
    occurred_at: str


class AlertSink(Protocol):
    """Pluggable alert delivery sink for Key Broker anomaly breaches."""

    async def emit(self, alert: SecurityAlert) -> None: ...


class LoggingAlertSink:
    """Logs anomaly alerts via the secret-redacting Key Broker logger."""

    async def emit(self, alert: SecurityAlert) -> None:
        logger.warning(
            "SECURITY_ALERT %s user_id=%s count=%d threshold=%d window_s=%d request_id=%s",
            alert.alert_type,
            alert.user_id or "global",
            alert.count,
            alert.threshold,
            alert.window_seconds,
            alert.request_id,
        )


class WebhookAlertSink:
    """Stub/HTTP webhook alert sink (dispatches JSON payload without blocking callers)."""

    def __init__(self, webhook_url: str) -> None:
        self._webhook_url = webhook_url.strip()

    async def emit(self, alert: SecurityAlert) -> None:
        if not self._webhook_url:
            return
        try:
            async with httpx.AsyncClient(timeout=2.0, follow_redirects=False) as client:
                await client.post(self._webhook_url, json=asdict(alert))
        except Exception:
            logger.warning(
                "Failed to deliver anomaly alert webhook request_id=%s", alert.request_id
            )


class CompositeAlertSink:
    """Fans out alerts to multiple configured AlertSink targets."""

    def __init__(self, sinks: list[AlertSink]) -> None:
        self._sinks = sinks

    async def emit(self, alert: SecurityAlert) -> None:
        for sink in self._sinks:
            await sink.emit(alert)


class SlidingWindowCounter(Protocol):
    """Sliding-window event counter backend."""

    async def increment_and_count(self, key: str, window_seconds: int, now_ms: int) -> int: ...


class RedisSlidingWindowCounter:
    """Redis sorted-set sliding window counter."""

    def __init__(self, redis_client: Any, prefix: str = "velqora:kb:rate:") -> None:
        self._redis = redis_client
        self._prefix = prefix

    async def increment_and_count(self, key: str, window_seconds: int, now_ms: int) -> int:
        namespaced = f"{self._prefix}{key}"
        cutoff = now_ms - (window_seconds * 1000)
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}"
        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(namespaced, 0, cutoff)
        pipe.zadd(namespaced, {member: now_ms})
        pipe.zcard(namespaced)
        pipe.expire(namespaced, window_seconds + 5)
        results = await pipe.execute()
        return int(results[2])


class InMemorySlidingWindowCounter:
    """In-memory sliding window counter for unit tests."""

    def __init__(self) -> None:
        self._buckets: dict[str, list[int]] = {}

    async def increment_and_count(self, key: str, window_seconds: int, now_ms: int) -> int:
        cutoff = now_ms - (window_seconds * 1000)
        events = [ts for ts in self._buckets.get(key, []) if ts > cutoff]
        events.append(now_ms)
        self._buckets[key] = events
        return len(events)


class DecryptRateMonitor:
    """Tracks per-user and global unwrap counts and fires AlertSink on threshold breach."""

    def __init__(
        self,
        *,
        counter: SlidingWindowCounter,
        alert_sink: AlertSink,
        window_seconds: int,
        user_threshold: int,
        global_threshold: int,
    ) -> None:
        self._counter = counter
        self._alert_sink = alert_sink
        self._window_seconds = window_seconds
        self._user_threshold = user_threshold
        self._global_threshold = global_threshold

    async def record_decrypt(
        self,
        *,
        user_id: str,
        request_id: str,
        now_ms: int | None = None,
    ) -> list[SecurityAlert]:
        ts_ms = int(time.time() * 1000) if now_ms is None else now_ms
        emitted: list[SecurityAlert] = []

        user_count = await self._counter.increment_and_count(
            f"user:{user_id}",
            self._window_seconds,
            ts_ms,
        )
        if user_count > self._user_threshold:
            alert = SecurityAlert(
                alert_type="decrypt_rate_user_spike",
                user_id=user_id,
                count=user_count,
                threshold=self._user_threshold,
                window_seconds=self._window_seconds,
                request_id=request_id,
                occurred_at=datetime.now(UTC).isoformat(),
            )
            await self._alert_sink.emit(alert)
            emitted.append(alert)

        global_count = await self._counter.increment_and_count(
            "global",
            self._window_seconds,
            ts_ms,
        )
        if global_count > self._global_threshold:
            alert = SecurityAlert(
                alert_type="decrypt_rate_global_spike",
                user_id=None,
                count=global_count,
                threshold=self._global_threshold,
                window_seconds=self._window_seconds,
                request_id=request_id,
                occurred_at=datetime.now(UTC).isoformat(),
            )
            await self._alert_sink.emit(alert)
            emitted.append(alert)

        return emitted
