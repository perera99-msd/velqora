"""Envelope encryption primitives: AES-256-GCM, 96-bit nonces, and unambiguous AAD."""

from __future__ import annotations

import hashlib
import os
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.secrets import SecretBytes, SecretStr

_AAD_PREFIX = b"velqora:vault:aad:v1"
DEK_SIZE_BYTES = 32
NONCE_SIZE_BYTES = 12


def encode_aad(user_id: str, provider_id: str, key_id: str) -> bytes:
    """Encode (user_id, provider_id, key_id) with explicit 4-byte big-endian lengths.

    Length-prefixing prevents delimiter-injection collisions such as
    ``('a||b', 'c', 'd')`` vs ``('a', 'b||c', 'd')``.
    """
    parts = (user_id, provider_id, key_id)
    if any(not part for part in parts):
        raise ValueError("user_id, provider_id, and key_id must all be non-empty")

    chunks = [_AAD_PREFIX]
    for part in parts:
        encoded = part.encode("utf-8")
        chunks.append(struct.pack(">I", len(encoded)))
        chunks.append(encoded)
    return b"".join(chunks)


def generate_dek() -> SecretBytes:
    """Generate a fresh cryptographically random 256-bit Data Encryption Key."""
    return SecretBytes(os.urandom(DEK_SIZE_BYTES))


def encrypt_api_key(
    dek: SecretBytes,
    plaintext: SecretStr,
    *,
    user_id: str,
    provider_id: str,
    key_id: str,
) -> tuple[bytes, bytes]:
    """Encrypt an API key using AES-256-GCM, fresh 96-bit nonce, and length-prefixed AAD."""
    dek_bytes = dek.get_secret_bytes()
    if len(dek_bytes) != DEK_SIZE_BYTES:
        raise ValueError("DEK must be 256 bits (32 bytes)")

    nonce = os.urandom(NONCE_SIZE_BYTES)
    aad = encode_aad(user_id, provider_id, key_id)
    ciphertext = AESGCM(dek_bytes).encrypt(
        nonce,
        plaintext.get_secret_value().encode("utf-8"),
        aad,
    )
    return ciphertext, nonce


def decrypt_api_key(
    dek: SecretBytes,
    ciphertext: bytes,
    nonce: bytes,
    *,
    user_id: str,
    provider_id: str,
    key_id: str,
) -> SecretStr:
    """Decrypt and authenticate an API key bound to (user_id, provider_id, key_id)."""
    dek_bytes = dek.get_secret_bytes()
    if len(dek_bytes) != DEK_SIZE_BYTES:
        raise ValueError("DEK must be 256 bits (32 bytes)")
    if len(nonce) != NONCE_SIZE_BYTES:
        raise ValueError("Nonce must be 96 bits (12 bytes)")

    aad = encode_aad(user_id, provider_id, key_id)
    raw = AESGCM(dek_bytes).decrypt(nonce, ciphertext, aad)
    return SecretStr(raw.decode("utf-8"))


def compute_masked_preview(plaintext: SecretStr) -> str:
    """Return last-4 character masked preview without exposing the secret."""
    raw = plaintext.get_secret_value()
    suffix = raw[-4:] if len(raw) >= 4 else raw
    return f"...{suffix}"


def compute_fingerprint(plaintext: SecretStr) -> str:
    """Return truncated SHA-256 hex fingerprint prefix (16 hex chars)."""
    digest = hashlib.sha256(plaintext.get_secret_value().encode("utf-8")).hexdigest()
    return digest[:16]
