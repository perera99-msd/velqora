"""Hub Virtual API Keys (uah_...) minting, per-key RPM limiting, and dual gateway auth."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from fastapi import HTTPException, Request, status

from ..core.rate_limit import RateLimitExceededError
from ..db.auth_repository import AuthRepository, SessionRecord, UserRecord
from ..db.virtual_keys_repository import VirtualKeyRecord, VirtualKeysRepository

VIRTUAL_KEY_PREFIX = "uah_"
VIRTUAL_KEY_DISPLAY_PREFIX_LEN = 10
VALID_VIRTUAL_KEY_SCOPES: frozenset[str] = frozenset({"chat.completions", "models.read"})


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


def generate_virtual_key() -> tuple[str, str, str]:
    """Generate a cryptographically random uah_... virtual key, prefix, and SHA-256 hex digest."""
    raw_token = f"{VIRTUAL_KEY_PREFIX}{secrets.token_urlsafe(32)}"
    key_prefix = raw_token[:VIRTUAL_KEY_DISPLAY_PREFIX_LEN]
    sha256_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    return raw_token, key_prefix, sha256_hash


def hash_virtual_key(raw_token: str) -> str:
    """Compute hex SHA-256 hash of a virtual key token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def compute_virtual_key_status(
    rec: VirtualKeyRecord,
    *,
    now: datetime | None = None,
) -> Literal["active", "revoked", "expired"]:
    """Derive current status for a virtual API key."""
    if rec.revoked_at is not None:
        return "revoked"
    ref = now or datetime.now(UTC)
    if rec.expires_at is not None and _as_utc(rec.expires_at) <= ref:
        return "expired"
    return "active"


def extract_bearer_token(request: Request) -> str | None:
    """Extract raw Bearer token from Authorization header if present."""
    raw = request.headers.get("authorization")
    if not raw:
        return None
    parts = raw.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


class VirtualKeyRateLimiter(Protocol):
    """Per-virtual-key sliding-window RPM limiter."""

    async def check_limit(self, *, virtual_key_id: str, rpm_limit: int) -> None: ...


class RedisVirtualKeyRateLimiter:
    """Production Redis sliding-window 60-second rate limiter keyed per virtual_key_id."""

    def __init__(self, redis_client: Any, *, window_seconds: int = 60) -> None:
        self._redis = redis_client
        self._window = max(1, window_seconds)

    async def check_limit(self, *, virtual_key_id: str, rpm_limit: int) -> None:
        now_ms = int(time.time() * 1000)
        cutoff = now_ms - (self._window * 1000)
        key = f"velqora:vk:rl:{virtual_key_id}"
        member = f"{now_ms}:{uuid.uuid4().hex[:8]}"
        pipe = self._redis.pipeline()
        pipe.zremrangebyscore(key, 0, cutoff)
        pipe.zadd(key, {member: now_ms})
        pipe.zcard(key)
        pipe.expire(key, self._window + 5)
        results = await pipe.execute()
        if int(results[2]) > rpm_limit:
            raise RateLimitExceededError(self._window)


class InMemoryVirtualKeyRateLimiter:
    """Deterministic in-memory per-virtual-key RPM limiter for unit/security tests."""

    def __init__(self, *, window_seconds: int = 60) -> None:
        self._window = max(1, window_seconds)
        self._hits: dict[str, list[float]] = {}

    async def check_limit(self, *, virtual_key_id: str, rpm_limit: int) -> None:
        now = time.time()
        cutoff = now - self._window
        recent = [ts for ts in self._hits.get(virtual_key_id, []) if ts > cutoff]
        recent.append(now)
        self._hits[virtual_key_id] = recent
        if len(recent) > rpm_limit:
            raise RateLimitExceededError(self._window)


@dataclass(frozen=True)
class GatewayPrincipal:
    """Unified caller identity resolved via session cookie or Virtual API Key (uah_...)."""

    user: UserRecord
    auth_type: Literal["session", "virtual_key"]

    @property
    def is_ops(self) -> bool:
        """Whether the caller has ops/admin privileges."""
        return bool(self.user.is_ops)

    session: SessionRecord | None = None
    virtual_key: VirtualKeyRecord | None = None


async def authenticate_virtual_key_token(
    *,
    raw_token: str,
    required_scope: str,
    auth_repo: AuthRepository,
    vk_repo: VirtualKeysRepository,
    vk_rate_limiter: VirtualKeyRateLimiter,
) -> GatewayPrincipal:
    """Validate a uah_... virtual key, enforce expiry/revocation/scope/RPM, and touch last_used."""
    if not raw_token.startswith(VIRTUAL_KEY_PREFIX):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid virtual API key",
        )

    presented_hash = hash_virtual_key(raw_token)
    rec = await vk_repo.get_virtual_key_by_hash(presented_hash)
    if rec is None or not hmac.compare_digest(rec.sha256_hash, presented_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid virtual API key",
        )

    now = datetime.now(UTC)
    if rec.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Virtual API key has been revoked",
        )
    if rec.expires_at is not None and _as_utc(rec.expires_at) <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Virtual API key has expired",
        )

    user = await auth_repo.get_user_by_id(rec.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid virtual API key",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "account_suspended",
                "message": "Account is suspended",
            },
        )

    if required_scope not in rec.scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Virtual API key lacks required scope '{required_scope}'",
        )

    try:
        await vk_rate_limiter.check_limit(
            virtual_key_id=rec.virtual_key_id,
            rpm_limit=rec.rpm_limit,
        )
    except RateLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Virtual API key rate limit exceeded",
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc

    await vk_repo.touch_virtual_key_last_used(
        user_id=rec.user_id,
        virtual_key_id=rec.virtual_key_id,
    )
    return GatewayPrincipal(
        user=user,
        auth_type="virtual_key",
        session=None,
        virtual_key=rec,
    )
