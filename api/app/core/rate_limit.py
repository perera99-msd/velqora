"""Redis per-IP and per-account rate limiting plus progressive failure lockout."""

from __future__ import annotations

import hashlib
import math
import time
import uuid
from typing import Any, Protocol


class RateLimitExceededError(Exception):
    """Raised when per-IP, per-account, or progressive lockout blocks an auth request."""

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__("Too many requests")
        self.retry_after_seconds = max(1, retry_after_seconds)


class AuthRateLimiter(Protocol):
    """Auth sliding-window rate limiter and progressive lockout interface."""

    async def check_rate_limit(
        self,
        *,
        route_group: str,
        client_ip: str,
        account_key: str | None = None,
    ) -> None: ...

    async def check_not_locked(self, *, account_key: str) -> None: ...

    async def record_failure(self, *, account_key: str) -> int: ...

    async def reset_failures(self, *, account_key: str) -> None: ...


def _acct_digest(account_key: str) -> str:
    return hashlib.sha256(account_key.strip().lower().encode("utf-8")).hexdigest()[:24]


class RedisAuthRateLimiter:
    """Production Redis sliding-window rate limiter + progressive lockout."""

    def __init__(
        self,
        redis_client: Any,
        *,
        window_seconds: int = 60,
        ip_max: int = 20,
        account_max: int = 10,
        lockout_threshold: int = 5,
        lockout_base_seconds: int = 30,
    ) -> None:
        self._redis = redis_client
        self._window = window_seconds
        self._ip_max = ip_max
        self._account_max = account_max
        self._lockout_threshold = lockout_threshold
        self._lockout_base = lockout_base_seconds

    async def _hit_window(self, key: str, limit: int) -> None:
        now_ms = int(time.time() * 1000)
        cutoff = now_ms - (self._window * 1000)
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}"
        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(key, 0, cutoff)
        pipe.zadd(key, {member: now_ms})
        pipe.zcard(key)
        pipe.expire(key, self._window + 5)
        results = await pipe.execute()
        if int(results[2]) > limit:
            raise RateLimitExceededError(self._window)

    async def check_rate_limit(
        self,
        *,
        route_group: str,
        client_ip: str,
        account_key: str | None = None,
    ) -> None:
        await self._hit_window(f"velqora:auth:rl:ip:{route_group}:{client_ip}", self._ip_max)
        if account_key:
            digest = _acct_digest(account_key)
            await self._hit_window(
                f"velqora:auth:rl:acct:{route_group}:{digest}",
                self._account_max,
            )

    async def check_not_locked(self, *, account_key: str) -> None:
        digest = _acct_digest(account_key)
        ttl = await self._redis.ttl(f"velqora:auth:lock:{digest}")
        if isinstance(ttl, int) and ttl > 0:
            raise RateLimitExceededError(ttl)

    async def record_failure(self, *, account_key: str) -> int:
        digest = _acct_digest(account_key)
        fail_key = f"velqora:auth:fail:{digest}"
        count = int(await self._redis.incr(fail_key))
        await self._redis.expire(fail_key, 3600)
        if count >= self._lockout_threshold:
            exponent = min(7, count - self._lockout_threshold)
            lock_seconds = min(3600, int(self._lockout_base * math.pow(2, exponent)))
            await self._redis.set(f"velqora:auth:lock:{digest}", "1", ex=lock_seconds)
            return lock_seconds
        return 0

    async def reset_failures(self, *, account_key: str) -> None:
        digest = _acct_digest(account_key)
        await self._redis.delete(f"velqora:auth:fail:{digest}", f"velqora:auth:lock:{digest}")


class InMemoryAuthRateLimiter:
    """In-memory rate limiter + progressive lockout for deterministic unit tests."""

    def __init__(
        self,
        *,
        window_seconds: int = 60,
        ip_max: int = 20,
        account_max: int = 10,
        lockout_threshold: int = 5,
        lockout_base_seconds: int = 30,
    ) -> None:
        self._window = window_seconds
        self._ip_max = ip_max
        self._account_max = account_max
        self._lockout_threshold = lockout_threshold
        self._lockout_base = lockout_base_seconds
        self._hits: dict[str, list[float]] = {}
        self._failures: dict[str, int] = {}
        self._locked_until: dict[str, float] = {}

    def _hit(self, key: str, limit: int) -> None:
        now = time.time()
        cutoff = now - self._window
        recent = [ts for ts in self._hits.get(key, []) if ts > cutoff]
        recent.append(now)
        self._hits[key] = recent
        if len(recent) > limit:
            raise RateLimitExceededError(self._window)

    async def check_rate_limit(
        self,
        *,
        route_group: str,
        client_ip: str,
        account_key: str | None = None,
    ) -> None:
        self._hit(f"ip:{route_group}:{client_ip}", self._ip_max)
        if account_key:
            self._hit(f"acct:{route_group}:{_acct_digest(account_key)}", self._account_max)

    async def check_not_locked(self, *, account_key: str) -> None:
        digest = _acct_digest(account_key)
        until = self._locked_until.get(digest, 0.0)
        now = time.time()
        if until > now:
            raise RateLimitExceededError(max(1, int(until - now)))

    async def record_failure(self, *, account_key: str) -> int:
        digest = _acct_digest(account_key)
        count = self._failures.get(digest, 0) + 1
        self._failures[digest] = count
        if count >= self._lockout_threshold:
            exponent = min(7, count - self._lockout_threshold)
            lock_seconds = min(3600, int(self._lockout_base * math.pow(2, exponent)))
            self._locked_until[digest] = time.time() + lock_seconds
            return lock_seconds
        return 0

    async def reset_failures(self, *, account_key: str) -> None:
        digest = _acct_digest(account_key)
        self._failures.pop(digest, None)
        self._locked_until.pop(digest, None)
