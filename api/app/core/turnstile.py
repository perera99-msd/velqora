"""Fail-closed Cloudflare Turnstile verification with local/test mock mode."""

from __future__ import annotations

from typing import Protocol

import httpx


class TurnstileFailedError(Exception):
    """Raised whenever Turnstile verification fails or cannot be completed."""


class TurnstileVerifier(Protocol):
    """Server-side bot verification interface."""

    async def verify(self, token: str, *, remote_ip: str | None = None) -> bool: ...


class CloudflareTurnstileVerifier:
    """Fail-closed production Turnstile verifier."""

    def __init__(
        self,
        *,
        secret_key: str,
        verify_url: str = "https://challenges.cloudflare.com/turnstile/v0/siteverify",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._secret_key = secret_key.strip()
        self._verify_url = verify_url
        self._transport = transport

    async def verify(self, token: str, *, remote_ip: str | None = None) -> bool:
        if not token or not token.strip() or not self._secret_key:
            return False
        data = {"secret": self._secret_key, "response": token.strip()}
        if remote_ip:
            data["remoteip"] = remote_ip
        try:
            async with httpx.AsyncClient(
                timeout=5.0,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                resp = await client.post(self._verify_url, data=data)
            if resp.status_code != 200:
                return False
            payload = resp.json()
            return bool(payload.get("success") is True)
        except Exception:
            # Strictly fail-closed on network/timeout/malformed JSON
            return False


class MockTurnstileVerifier:
    """Mock Turnstile verifier strictly gated to local/test environments."""

    def __init__(
        self,
        *,
        app_env: str,
        valid_token: str = "mock-turnstile-pass",  # noqa: S107 - local/test mock only
    ) -> None:
        if app_env not in {"local", "test"}:
            raise RuntimeError("MockTurnstileVerifier is forbidden outside local/test environments")
        self._valid_token = valid_token

    async def verify(self, token: str, *, remote_ip: str | None = None) -> bool:
        del remote_ip
        return bool(token and token == self._valid_token)
