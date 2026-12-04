"""Signed double-submit CSRF token generation and verification."""

from __future__ import annotations

import hashlib
import hmac
import secrets


def mint_csrf_token(secret: bytes, *, scope_id: str = "anon") -> str:
    """Mint ``<nonce>.<hmac>`` CSRF token signed with server CSRF secret."""
    nonce = secrets.token_urlsafe(24)
    sig = hmac.new(secret, f"{scope_id}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return f"{nonce}.{sig}"


def verify_csrf_token(
    *,
    cookie_token: str | None,
    header_token: str | None,
    secret: bytes,
    scope_id: str = "anon",
) -> bool:
    """Verify matching double-submit cookie & header plus valid HMAC signature."""
    if not cookie_token or not header_token:
        return False
    if not hmac.compare_digest(cookie_token.encode("utf-8"), header_token.encode("utf-8")):
        return False
    parts = header_token.split(".", 1)
    if len(parts) != 2:
        return False
    nonce, provided_sig = parts
    expected_sig = hmac.new(secret, f"{scope_id}:{nonce}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided_sig.encode("ascii"), expected_sig.encode("ascii"))
