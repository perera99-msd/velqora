"""Shared pytest configuration and deterministic test fixtures."""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
KEY_BROKER_DIR = REPO_ROOT / "key-broker"

for p in (str(REPO_ROOT), str(SCRIPTS_DIR), str(KEY_BROKER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

if TYPE_CHECKING:
    from app.core.config import KeyRef


class StubLocalKms:
    """In-process deterministic KMS test double tracking key_version wrapping."""

    def __init__(self) -> None:
        self.wrap_calls = 0
        self.unwrap_calls = 0

    async def wrap(self, dek: bytes, key_ref: KeyRef) -> bytes:
        self.wrap_calls += 1
        kv = key_ref.key_version
        return f"v{kv}:".encode("ascii") + base64.b64encode(dek)

    async def unwrap(self, wrapped: bytes, key_ref: KeyRef) -> bytes:
        self.unwrap_calls += 1
        kv = key_ref.key_version
        prefix = f"v{kv}:".encode("ascii")
        if not wrapped.startswith(prefix):
            raise ValueError("KMS key_version mismatch")
        return base64.b64decode(wrapped[len(prefix) :])


def generate_ed25519_pair() -> tuple[Ed25519PrivateKey, str]:
    """Generate an Ed25519 private key and its base64url public key string."""
    priv = Ed25519PrivateKey.generate()
    pub_raw = priv.public_key().public_bytes(
        encoding=Encoding.Raw, format=PublicFormat.Raw
    )
    pub_b64 = base64.urlsafe_b64encode(pub_raw).rstrip(b"=").decode("ascii")
    return priv, pub_b64


def export_ed25519_private_b64(priv: Ed25519PrivateKey) -> str:
    raw = priv.private_bytes(
        encoding=Encoding.Raw,
        format=PrivateFormat.Raw,
        encryption_algorithm=NoEncryption(),
    )
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
