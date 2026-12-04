"""Argon2id password hashing, timing equalization, token hashing, and TOTP AES-GCM crypto."""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class PasswordService:
    """Argon2id password hasher with constant-work timing equalization for unknown accounts."""

    def __init__(
        self,
        *,
        time_cost: int = 2,
        memory_cost: int = 19456,
        parallelism: int = 1,
    ) -> None:
        self._hasher = PasswordHasher(
            time_cost=time_cost,
            memory_cost=memory_cost,
            parallelism=parallelism,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        # Precomputed dummy hash executed when user does not exist so timing matches valid users
        self._dummy_hash = self._hasher.hash("velqora-timing-equalizer-sentinel")

    def hash_password(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify_password(self, password_hash: str | None, candidate_password: str) -> bool:
        target = password_hash or self._dummy_hash
        try:
            ok = self._hasher.verify(target, candidate_password)
        except (VerifyMismatchError, InvalidHashError):
            return False
        if password_hash is None:
            return False
        return bool(ok)


def hash_token(raw_token: str) -> str:
    """Return lowercase SHA-256 hex digest for session/reset/verification/reauth tokens."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_opaque_token() -> str:
    """Generate a 256-bit cryptographically random URL-safe opaque token."""
    return secrets.token_urlsafe(32)


def constant_time_equal(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def encrypt_totp_secret(secret: str, *, user_id: str, key: bytes) -> tuple[bytes, bytes]:
    """Encrypt a base32 TOTP secret at rest using AES-256-GCM bound to user_id."""
    if len(key) != 32:
        raise ValueError("TOTP encryption key must be 32 bytes")
    nonce = os.urandom(12)
    aad = f"velqora:totp:v1:{user_id}".encode()
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("utf-8"), aad)
    return ciphertext, nonce


def decrypt_totp_secret(ciphertext: bytes, nonce: bytes, *, user_id: str, key: bytes) -> str:
    """Decrypt a stored TOTP secret bound to user_id."""
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError("Invalid TOTP key or nonce length")
    aad = f"velqora:totp:v1:{user_id}".encode()
    raw = AESGCM(key).decrypt(nonce, ciphertext, aad)
    return raw.decode("utf-8")
