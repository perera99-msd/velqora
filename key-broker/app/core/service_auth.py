"""Ed25519 service-to-service JWT authentication and Redis jti anti-replay."""

from __future__ import annotations

import base64
import hmac
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ServiceScope = Literal[
    "store", "replace", "unwrap", "delete", "shred", "test", "use", "audit", "kill_switch"
]
VALID_SCOPES: frozenset[str] = frozenset(
    {"store", "replace", "unwrap", "delete", "shred", "test", "use", "audit", "kill_switch"}
)
EXPECTED_AUD = "key-broker"
EXPECTED_SUB = "api"
MAX_TOKEN_TTL_SECONDS = 60


class ServiceAuthError(Exception):
    """Raised on any service-token failure (always maps to generic 401)."""


class ReplayStore(Protocol):
    """Stores seen token jti values with TTL >= token remaining lifetime."""

    async def claim_jti(self, jti: str, ttl_seconds: int) -> bool:
        """Return True if jti is fresh and claimed; False if already replayed."""
        ...


class RedisReplayStore:
    """Redis SET NX EX anti-replay cache."""

    def __init__(self, redis_client: Any, prefix: str = "velqora:kb:jti:") -> None:
        self._redis = redis_client
        self._prefix = prefix

    async def claim_jti(self, jti: str, ttl_seconds: int) -> bool:
        ttl = max(1, ttl_seconds)
        result = await self._redis.set(f"{self._prefix}{jti}", "1", ex=ttl, nx=True)
        return bool(result)


class InMemoryReplayStore:
    """Deterministic in-memory anti-replay cache for unit tests."""

    def __init__(self) -> None:
        self._seen: dict[str, float] = {}

    async def claim_jti(self, jti: str, ttl_seconds: int) -> bool:
        now = time.time()
        expired = [k for k, exp_at in self._seen.items() if exp_at <= now]
        for k in expired:
            self._seen.pop(k, None)
        if jti in self._seen:
            return False
        self._seen[jti] = now + max(1, ttl_seconds)
        return True


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def load_ed25519_public_key(b64_raw: str) -> Ed25519PublicKey:
    raw = _b64url_decode(b64_raw.strip())
    if len(raw) != 32:
        raise ValueError("Ed25519 public key must be 32 raw bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


def load_ed25519_private_key(b64_raw: str) -> Ed25519PrivateKey:
    raw = _b64url_decode(b64_raw.strip())
    if len(raw) != 32:
        raise ValueError("Ed25519 private key must be 32 raw bytes")
    return Ed25519PrivateKey.from_private_bytes(raw)


def sign_service_token(
    private_key: Ed25519PrivateKey,
    *,
    scope: ServiceScope,
    ttl_seconds: int = 30,
    jti: str | None = None,
    aud: str = EXPECTED_AUD,
    sub: str = EXPECTED_SUB,
    iat: int | None = None,
    exp: int | None = None,
) -> str:
    """Sign a compact EdDSA JWT for internal Gateway -> Key Broker calls."""
    now = int(time.time()) if iat is None else iat
    token_exp = now + ttl_seconds if exp is None else exp
    header = {"alg": "EdDSA", "typ": "JWT"}
    payload = {
        "aud": aud,
        "sub": sub,
        "scope": scope,
        "iat": now,
        "exp": token_exp,
        "jti": jti or str(uuid.uuid4()),
    }
    signing_input = (
        f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    )
    signature = private_key.sign(signing_input.encode("ascii"))
    return f"{signing_input}.{_b64url_encode(signature)}"


@dataclass(frozen=True)
class VerifiedServiceClaims:
    sub: str
    aud: str
    scope: str
    jti: str
    exp: int


async def verify_service_token(
    token: str,
    *,
    public_key: Ed25519PublicKey,
    required_scope: ServiceScope,
    replay_store: ReplayStore,
    now_ts: int | None = None,
) -> VerifiedServiceClaims:
    """Verify Ed25519 signature, aud, sub, scope, exp<=60s, and non-replayed jti."""
    if not token:
        raise ServiceAuthError("Missing token")

    parts = token.split(".")
    if len(parts) != 3:
        raise ServiceAuthError("Malformed token")

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64))
        payload = json.loads(_b64url_decode(payload_b64))
        signature = _b64url_decode(sig_b64)
    except Exception as exc:
        raise ServiceAuthError("Invalid encoding") from exc

    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise ServiceAuthError("Invalid claims")
    if header.get("alg") != "EdDSA":
        raise ServiceAuthError("Unsupported alg")

    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    try:
        public_key.verify(signature, signing_input)
    except InvalidSignature as exc:
        raise ServiceAuthError("Bad signature") from exc

    aud = payload.get("aud")
    sub = payload.get("sub")
    scope = payload.get("scope")
    jti = payload.get("jti")
    exp = payload.get("exp")
    iat = payload.get("iat")

    if not isinstance(aud, str) or not hmac.compare_digest(aud, EXPECTED_AUD):
        raise ServiceAuthError("Invalid aud")
    if not isinstance(sub, str) or not hmac.compare_digest(sub, EXPECTED_SUB):
        raise ServiceAuthError("Invalid sub")
    if (
        not isinstance(scope, str)
        or scope not in VALID_SCOPES
        or not hmac.compare_digest(scope, required_scope)
    ):
        raise ServiceAuthError("Invalid scope")
    if not isinstance(jti, str) or len(jti) < 8:
        raise ServiceAuthError("Invalid jti")
    if not isinstance(exp, int) or not isinstance(iat, int):
        raise ServiceAuthError("Invalid timestamps")

    now = int(time.time()) if now_ts is None else now_ts
    if exp <= now:
        raise ServiceAuthError("Token expired")
    if exp - iat > MAX_TOKEN_TTL_SECONDS or exp - now > MAX_TOKEN_TTL_SECONDS:
        raise ServiceAuthError("Token TTL exceeds maximum 60s")

    remaining_ttl = max(1, exp - now)
    fresh = await replay_store.claim_jti(jti, remaining_ttl)
    if not fresh:
        raise ServiceAuthError("Replayed jti")

    return VerifiedServiceClaims(sub=sub, aud=aud, scope=scope, jti=jti, exp=exp)
