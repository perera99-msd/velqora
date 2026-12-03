"""Runtime hardening and envelope encryption interfaces for the Key Broker."""

from __future__ import annotations

import hmac
import sys
from dataclasses import dataclass
from typing import Protocol


def disable_core_dumps() -> bool:
    """Disable POSIX process core dumps (RLIMIT_CORE=0) to protect plaintext keys in memory.

    Returns True when POSIX RLIMIT_CORE=0 is applied, False on non-POSIX hosts (e.g. Windows).
    """
    if sys.platform == "win32":
        # The `resource` module does not exist on Windows; containers always run on Linux.
        return False

    import resource

    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, OSError):
        return False
    return True


def verify_internal_token(provided_token: str, expected_token: str) -> bool:
    """Verify internal Gateway-to-Broker shared credentials using constant-time comparison."""
    if not provided_token or not expected_token:
        return False
    return hmac.compare_digest(
        provided_token.encode("utf-8"),
        expected_token.encode("utf-8"),
    )


def build_aad(user_id: str, provider_id: str, key_id: str) -> bytes:
    """Construct canonical AES-256-GCM AAD owner binding bytes."""
    if not user_id or not provider_id or not key_id:
        raise ValueError("user_id, provider_id, and key_id are mandatory for AAD binding")
    return f"{user_id}||{provider_id}||{key_id}".encode()


@dataclass(frozen=True)
class WrappedDekRecord:
    """Metadata and KMS-wrapped per-user Data Encryption Key."""

    user_id: str
    wrapped_dek: bytes
    key_version: int
    dek_version: int


class KmsKeyWrapper(Protocol):
    """Protocol implemented in Sprint 1 (ADR-003) by Cloud KMS providers."""

    async def wrap_dek(self, plaintext_dek: bytes, *, key_version: int) -> bytes: ...

    async def unwrap_dek(self, wrapped_dek: bytes, *, key_version: int) -> bytes: ...


class EnvelopeVaultService(Protocol):
    """Sprint 1 interface for AES-256-GCM AAD envelope key operations."""

    async def store_key(
        self,
        *,
        user_id: str,
        provider_id: str,
        key_id: str,
        plaintext_key: str,
    ) -> dict[str, object]: ...

    async def unwrap_single_call(
        self,
        *,
        user_id: str,
        provider_id: str,
        key_id: str,
    ) -> str: ...

    async def crypto_shred_user(self, *, user_id: str) -> None: ...
