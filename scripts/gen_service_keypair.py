"""Generate a local-only Ed25519 service authentication keypair into gitignored .env.local.

Usage:
    python scripts/gen_service_keypair.py
"""

from __future__ import annotations

import base64
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def generate_and_write_env_local(output_path: Path | None = None) -> Path:
    """Create a fresh Ed25519 keypair and write it strictly to a gitignored .env.local file."""
    target = output_path or (REPO_ROOT / ".env.local")
    private_key = Ed25519PrivateKey.generate()
    private_raw = private_key.private_bytes(
        encoding=Encoding.Raw,
        format=PrivateFormat.Raw,
        encryption_algorithm=NoEncryption(),
    )
    public_raw = private_key.public_key().public_bytes(
        encoding=Encoding.Raw,
        format=PublicFormat.Raw,
    )

    priv_b64 = _b64url(private_raw)
    pub_b64 = _b64url(public_raw)

    lines = [
        "# Local-only Ed25519 service auth keys (gitignored — NEVER commit)",
        f"SERVICE_AUTH_PRIVATE_KEY={priv_b64}",
        f"SERVICE_AUTH_PUBLIC_KEY={pub_b64}",
        "",
    ]
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


if __name__ == "__main__":
    written = generate_and_write_env_local()
    print(f"Wrote local Ed25519 service keypair to {written.name} (gitignored).")
