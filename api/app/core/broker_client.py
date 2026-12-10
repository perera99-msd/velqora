"""Authenticated Gateway client for the Zone 4 Isolated Key Broker."""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any, Literal

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from ..gateway.secrets import SecretStr
from ..telemetry.context import TraceContextManager, get_current_trace_context
from ..telemetry.metrics import REGISTRY

ServiceScope = Literal[
    "store", "replace", "unwrap", "delete", "shred", "test", "use", "audit", "kill_switch"
]


class BrokerClientError(RuntimeError):
    """Raised when the isolated Key Broker returns an error or is unreachable."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def load_private_key(b64_raw: str) -> Ed25519PrivateKey:
    raw = _b64url_decode(b64_raw.strip())
    if len(raw) != 32:
        raise ValueError("SERVICE_AUTH_PRIVATE_KEY must decode to 32 raw Ed25519 bytes")
    return Ed25519PrivateKey.from_private_bytes(raw)


def mint_broker_token(
    private_key: Ed25519PrivateKey,
    *,
    scope: ServiceScope,
    ttl_seconds: int = 30,
) -> str:
    """Sign a short-lived Ed25519 JWT (aud=key-broker, sub=api, exp<=60s, jti)."""
    if not 1 <= ttl_seconds <= 60:
        raise ValueError("Service token TTL must be between 1 and 60 seconds")
    now = int(time.time())
    header = {"alg": "EdDSA", "typ": "JWT"}
    payload = {
        "aud": "key-broker",
        "sub": "api",
        "scope": scope,
        "iat": now,
        "exp": now + ttl_seconds,
        "jti": str(uuid.uuid4()),
    }
    signing_input = (
        f"{_b64url_encode(json.dumps(header, separators=(',', ':')).encode('utf-8'))}."
        f"{_b64url_encode(json.dumps(payload, separators=(',', ':')).encode('utf-8'))}"
    )
    signature = private_key.sign(signing_input.encode("ascii"))
    return f"{signing_input}.{_b64url_encode(signature)}"


class BrokerClient:
    """Async HTTP client talking exclusively to Zone 4 (key-broker/) with Ed25519 tokens."""

    def __init__(
        self,
        *,
        base_url: str,
        private_key_b64: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._private_key_b64 = private_key_b64.strip()
        self._transport = transport

    def _mint_headers(self, scope: ServiceScope, request_id: str) -> dict[str, str]:
        if not self._private_key_b64 or self._private_key_b64 == "CHANGE_ME_LOCAL_ONLY":
            raise BrokerClientError(503, "BROKER_UNCONFIGURED", "Service signing key missing")
        priv = load_private_key(self._private_key_b64)
        token = mint_broker_token(priv, scope=scope)
        active_ctx = get_current_trace_context()
        if active_ctx is not None:
            child_ctx = active_ctx.child_span()
            traceparent = child_ctx.to_traceparent()
            effective_req_id = request_id or active_ctx.request_id or str(uuid.uuid4())
        else:
            mgr = TraceContextManager()
            mgr.set_request_id(request_id)
            fresh_ctx = mgr.to_context()
            traceparent = fresh_ctx.to_traceparent()
            effective_req_id = request_id or (fresh_ctx.request_id or str(uuid.uuid4()))
        return {
            "Authorization": f"Bearer {token}",
            "X-Request-Id": effective_req_id,
            "traceparent": traceparent,
        }

    async def _post(
        self,
        path: str,
        *,
        scope: ServiceScope,
        request_id: str,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers = self._mint_headers(scope, request_id)
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=5.0,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                resp = await client.post(path, json=json_body, headers=headers)
        except httpx.HTTPError as exc:
            raise BrokerClientError(503, "BROKER_UNREACHABLE", "Key Broker unavailable") from exc

        if resp.status_code >= 400:
            code = "BROKER_ERROR"
            msg = "Key Broker rejected request"
            if resp.headers.get("content-type", "").startswith("application/json"):
                try:
                    err = resp.json().get("error", {})
                    code = str(err.get("code", code))
                    msg = str(err.get("message", msg))
                except (ValueError, AttributeError):
                    code = "BROKER_ERROR"
            raise BrokerClientError(resp.status_code, code, msg)
        return dict(resp.json())

    async def _get(
        self,
        path: str,
        *,
        scope: ServiceScope,
        request_id: str,
    ) -> dict[str, Any]:
        headers = self._mint_headers(scope, request_id)
        try:
            async with httpx.AsyncClient(
                base_url=self._base_url,
                timeout=5.0,
                follow_redirects=False,
                transport=self._transport,
            ) as client:
                resp = await client.get(path, headers=headers)
        except httpx.HTTPError as exc:
            raise BrokerClientError(503, "BROKER_UNREACHABLE", "Key Broker unavailable") from exc

        if resp.status_code >= 400:
            code = "BROKER_ERROR"
            msg = "Key Broker rejected request"
            if resp.headers.get("content-type", "").startswith("application/json"):
                try:
                    err = resp.json().get("error", {})
                    code = str(err.get("code", code))
                    msg = str(err.get("message", msg))
                except (ValueError, AttributeError):
                    code = "BROKER_ERROR"
            raise BrokerClientError(resp.status_code, code, msg)
        return dict(resp.json())

    async def store_key(
        self,
        *,
        user_id: str,
        provider_id: str,
        plaintext: str,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._post(
            "/internal/v1/keys/store",
            scope="store",
            request_id=request_id,
            json_body={
                "user_id": user_id,
                "provider_id": provider_id,
                "plaintext": plaintext,
            },
        )

    async def replace_key(
        self,
        *,
        user_id: str,
        key_id: str,
        plaintext: str,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._post(
            "/internal/v1/keys/replace",
            scope="replace",
            request_id=request_id,
            json_body={
                "user_id": user_id,
                "key_id": key_id,
                "plaintext": plaintext,
            },
        )

    async def unwrap_for_call(
        self,
        *,
        user_id: str,
        key_id: str,
        provider_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        payload = await self._post(
            "/internal/v1/keys/unwrap-for-call",
            scope="unwrap",
            request_id=request_id,
            json_body={
                "user_id": user_id,
                "key_id": key_id,
                "provider_id": provider_id,
            },
        )
        raw_plaintext = payload.pop("plaintext", None)
        if isinstance(raw_plaintext, str):
            payload["plaintext"] = SecretStr(raw_plaintext)
        del raw_plaintext
        REGISTRY.inc_key_broker_decrypt(service="key-broker")
        return payload

    async def record_test(
        self,
        *,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._post(
            "/internal/v1/keys/record-test",
            scope="test",
            request_id=request_id,
            json_body={
                "user_id": user_id,
                "key_id": key_id,
                "mark_invalid": mark_invalid,
            },
        )

    async def record_use(
        self,
        *,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._post(
            "/internal/v1/keys/record-use",
            scope="use",
            request_id=request_id,
            json_body={
                "user_id": user_id,
                "key_id": key_id,
                "mark_invalid": mark_invalid,
            },
        )

    async def delete_key(
        self,
        *,
        user_id: str,
        key_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._post(
            "/internal/v1/keys/delete",
            scope="delete",
            request_id=request_id,
            json_body={"user_id": user_id, "key_id": key_id},
        )

    async def shred_user(
        self,
        *,
        user_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        return await self._post(
            f"/internal/v1/users/{user_id}/shred",
            scope="shred",
            request_id=request_id,
            json_body=None,
        )

    async def crypto_shred_user(
        self,
        *,
        user_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        """Destroy user's wrapped DEK and vault key rows in Zone 4."""
        return await self.shred_user(user_id=user_id, request_id=request_id)

    async def list_user_audit(
        self,
        *,
        user_id: str,
        request_id: str,
    ) -> dict[str, Any]:
        """Retrieve non-secret vault audit log entries for GDPR data export."""
        return await self._get(
            f"/internal/v1/users/{user_id}/audit",
            scope="audit",
            request_id=request_id,
        )

    async def get_kill_switch(self, *, request_id: str) -> dict[str, Any]:
        """Read current emergency kill-switch state from Zone 4 Key Broker."""
        return await self._get(
            "/internal/v1/kill-switch",
            scope="kill_switch",
            request_id=request_id,
        )

    async def set_kill_switch(
        self,
        *,
        global_decrypt_disabled: bool,
        disabled_providers: list[str],
        reason: str,
        request_id: str,
    ) -> dict[str, Any]:
        """Propagate emergency global/per-provider decrypt kill-switch to Zone 4 Key Broker."""
        return await self._post(
            "/internal/v1/kill-switch",
            scope="kill_switch",
            request_id=request_id,
            json_body={
                "global_decrypt_disabled": global_decrypt_disabled,
                "disabled_providers": disabled_providers,
                "reason": reason,
            },
        )
