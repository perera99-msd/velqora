"""WebAuthn / Passkeys service backed by Duo's webauthn (py_webauthn) v2 library."""

from __future__ import annotations

import base64
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)


class ChallengeStore(Protocol):
    """Stores single-use short-lived WebAuthn challenges."""

    async def put_challenge(
        self,
        challenge_id: str,
        *,
        challenge_b64: str,
        user_id: str | None,
        ttl_seconds: int = 300,
    ) -> None: ...

    async def pop_challenge(self, challenge_id: str) -> tuple[bytes, str | None] | None: ...


class RedisChallengeStore:
    def __init__(self, redis_client: Any, prefix: str = "velqora:auth:webauthn:") -> None:
        self._redis = redis_client
        self._prefix = prefix

    async def put_challenge(
        self,
        challenge_id: str,
        *,
        challenge_b64: str,
        user_id: str | None,
        ttl_seconds: int = 300,
    ) -> None:
        payload = json.dumps({"c": challenge_b64, "u": user_id})
        await self._redis.set(f"{self._prefix}{challenge_id}", payload, ex=ttl_seconds)

    async def pop_challenge(self, challenge_id: str) -> tuple[bytes, str | None] | None:
        key = f"{self._prefix}{challenge_id}"
        raw = await self._redis.getdel(key)
        if not raw:
            return None
        data = json.loads(raw)
        return base64.urlsafe_b64decode(data["c"] + "=="), data.get("u")


class InMemoryChallengeStore:
    def __init__(self) -> None:
        self._items: dict[str, tuple[bytes, str | None, float]] = {}

    async def put_challenge(
        self,
        challenge_id: str,
        *,
        challenge_b64: str,
        user_id: str | None,
        ttl_seconds: int = 300,
    ) -> None:
        padded = challenge_b64 + "=" * (-len(challenge_b64) % 4)
        self._items[challenge_id] = (
            base64.urlsafe_b64decode(padded),
            user_id,
            time.time() + ttl_seconds,
        )

    async def pop_challenge(self, challenge_id: str) -> tuple[bytes, str | None] | None:
        item = self._items.pop(challenge_id, None)
        if item is None:
            return None
        challenge_bytes, uid, exp = item
        if exp <= time.time():
            return None
        return challenge_bytes, uid


@dataclass(frozen=True)
class VerifiedPasskeyRegistration:
    credential_id: bytes
    public_key: bytes
    sign_count: int


@dataclass(frozen=True)
class VerifiedPasskeyAssertion:
    credential_id: bytes
    new_sign_count: int


class WebAuthnService:
    """Generates and verifies WebAuthn passkey ceremonies."""

    def __init__(
        self,
        *,
        rp_id: str,
        rp_name: str,
        origin: str,
        challenge_store: ChallengeStore,
    ) -> None:
        self._rp_id = rp_id
        self._rp_name = rp_name
        self._origin = origin
        self._challenges = challenge_store

    async def create_registration_options(
        self,
        *,
        user_id: str,
        user_email: str,
        existing_credential_ids: list[bytes],
    ) -> tuple[str, dict[str, Any]]:
        options = generate_registration_options(
            rp_id=self._rp_id,
            rp_name=self._rp_name,
            user_id=user_id.encode("utf-8"),
            user_name=user_email,
            user_display_name=user_email,
            exclude_credentials=[
                PublicKeyCredentialDescriptor(id=cid) for cid in existing_credential_ids
            ],
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.PREFERRED,
            ),
        )
        challenge_id = str(uuid.uuid4())
        challenge_b64 = base64.urlsafe_b64encode(options.challenge).rstrip(b"=").decode("ascii")
        await self._challenges.put_challenge(
            challenge_id,
            challenge_b64=challenge_b64,
            user_id=user_id,
        )
        return challenge_id, json.loads(options_to_json(options))

    async def verify_registration(
        self,
        *,
        challenge_id: str,
        expected_user_id: str,
        credential_json: dict[str, Any],
    ) -> VerifiedPasskeyRegistration:
        popped = await self._challenges.pop_challenge(challenge_id)
        if popped is None:
            raise ValueError("Missing or expired WebAuthn registration challenge")
        challenge, stored_uid = popped
        if stored_uid != expected_user_id:
            raise ValueError("Challenge user mismatch")

        verified = verify_registration_response(
            credential=credential_json,
            expected_challenge=challenge,
            expected_rp_id=self._rp_id,
            expected_origin=self._origin,
            require_user_verification=False,
        )
        return VerifiedPasskeyRegistration(
            credential_id=verified.credential_id,
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
        )

    async def create_authentication_options(
        self,
        *,
        user_id: str | None,
        allow_credential_ids: list[bytes],
    ) -> tuple[str, dict[str, Any]]:
        options = generate_authentication_options(
            rp_id=self._rp_id,
            allow_credentials=[
                PublicKeyCredentialDescriptor(id=cid) for cid in allow_credential_ids
            ],
            user_verification=UserVerificationRequirement.PREFERRED,
        )
        challenge_id = str(uuid.uuid4())
        challenge_b64 = base64.urlsafe_b64encode(options.challenge).rstrip(b"=").decode("ascii")
        await self._challenges.put_challenge(
            challenge_id,
            challenge_b64=challenge_b64,
            user_id=user_id,
        )
        return challenge_id, json.loads(options_to_json(options))

    async def verify_authentication(
        self,
        *,
        challenge_id: str,
        credential_json: dict[str, Any],
        credential_public_key: bytes,
        current_sign_count: int,
        expected_user_id: str | None = None,
    ) -> VerifiedPasskeyAssertion:
        popped = await self._challenges.pop_challenge(challenge_id)
        if popped is None:
            raise ValueError("Missing or expired WebAuthn authentication challenge")
        challenge, stored_uid = popped
        if (
            expected_user_id is not None
            and stored_uid is not None
            and stored_uid != expected_user_id
        ):
            raise ValueError("Challenge user mismatch")

        verified = verify_authentication_response(
            credential=credential_json,
            expected_challenge=challenge,
            expected_rp_id=self._rp_id,
            expected_origin=self._origin,
            credential_public_key=credential_public_key,
            credential_current_sign_count=current_sign_count,
            require_user_verification=False,
        )
        return VerifiedPasskeyAssertion(
            credential_id=verified.credential_id,
            new_sign_count=verified.new_sign_count,
        )
