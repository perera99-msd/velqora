"""Auth & metadata persistence (PostgreSQL under web_role + RLS, plus InMemory test double)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


@dataclass
class UserRecord:
    user_id: str
    email: str
    email_verified: bool
    is_active: bool
    password_hash: str
    created_at: datetime
    is_ops: bool = False


@dataclass
class TotpSecretRecord:
    user_id: str
    encrypted_secret: bytes
    nonce: bytes
    enabled: bool
    verified_at: datetime | None


@dataclass
class PasskeyRecord:
    passkey_id: str
    user_id: str
    credential_id: bytes
    public_key: bytes
    sign_count: int
    label: str
    created_at: datetime
    last_used_at: datetime | None


@dataclass
class SessionRecord:
    session_id: str
    session_id_hash: str
    user_id: str
    mfa_verified: bool
    user_agent: str | None
    ip_address: str | None
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None


@dataclass
class ReauthGrantRecord:
    grant_id: str
    grant_token_hash: str
    user_id: str
    session_id: str
    method: str
    expires_at: datetime
    consumed_at: datetime | None


@dataclass
class TokenRecord:
    token_id: str
    user_id: str
    token_hash: str
    expires_at: datetime
    used_at: datetime | None


@dataclass
class KeyMetadataRecord:
    key_id: str
    user_id: str
    provider_id: str
    masked_preview: str
    fingerprint: str
    status: str
    created_at: datetime


class AuthRepository(Protocol):
    """Persistence contract shared between Postgres web_role and InMemory test double."""

    async def create_user(
        self,
        *,
        email: str,
        password_hash: str,
    ) -> UserRecord | None: ...

    async def get_user_by_email(self, email: str) -> UserRecord | None: ...

    async def get_user_by_id(self, user_id: str) -> UserRecord | None: ...

    async def mark_email_verified(self, user_id: str) -> None: ...

    async def update_password_hash(self, *, user_id: str, password_hash: str) -> None: ...

    async def create_verification_token(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None: ...

    async def consume_verification_token(self, token_hash: str) -> str | None: ...

    async def create_reset_token(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None: ...

    async def consume_reset_token(self, token_hash: str) -> str | None: ...

    async def upsert_totp_secret(
        self,
        *,
        user_id: str,
        encrypted_secret: bytes,
        nonce: bytes,
    ) -> None: ...

    async def get_totp_secret(self, user_id: str) -> TotpSecretRecord | None: ...

    async def set_totp_enabled(self, *, user_id: str, enabled: bool) -> None: ...

    async def delete_totp_secret(self, user_id: str) -> None: ...

    async def insert_passkey(
        self,
        *,
        user_id: str,
        credential_id: bytes,
        public_key: bytes,
        sign_count: int,
        label: str,
    ) -> PasskeyRecord: ...

    async def list_passkeys(self, user_id: str) -> list[PasskeyRecord]: ...

    async def get_passkey_by_credential_id(
        self,
        credential_id: bytes,
    ) -> PasskeyRecord | None: ...

    async def update_passkey_sign_count(
        self, *, user_id: str, passkey_id: str, sign_count: int
    ) -> None: ...

    async def delete_passkey(self, *, user_id: str, passkey_id: str) -> bool: ...

    async def create_session(
        self,
        *,
        user_id: str,
        session_id_hash: str,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
    ) -> SessionRecord: ...

    async def get_session_by_hash(self, session_id_hash: str) -> SessionRecord | None: ...

    async def touch_session(self, *, session_id: str, user_id: str) -> None: ...

    async def revoke_session(self, *, session_id: str, user_id: str) -> bool: ...

    async def revoke_all_sessions(self, user_id: str) -> int: ...

    async def list_sessions(self, user_id: str) -> list[SessionRecord]: ...

    async def rotate_session(
        self,
        *,
        old_session_id: str,
        user_id: str,
        new_session_id_hash: str,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
    ) -> SessionRecord: ...

    async def create_reauth_grant(
        self,
        *,
        user_id: str,
        session_id: str,
        grant_token_hash: str,
        method: str,
        expires_at: datetime,
    ) -> ReauthGrantRecord: ...

    async def get_valid_reauth_grant(
        self,
        *,
        user_id: str,
        session_id: str,
        grant_token_hash: str,
    ) -> ReauthGrantRecord | None: ...

    async def list_key_metadata(self, user_id: str) -> list[KeyMetadataRecord]: ...

    async def set_user_active(self, *, user_id: str, is_active: bool) -> UserRecord | None: ...

    async def delete_user_account(self, user_id: str) -> bool: ...


class PostgresAuthRepository:
    """Async PostgreSQL auth & metadata repository running strictly under web_role + RLS."""

    def __init__(self, database_url: str) -> None:
        self._engine: AsyncEngine = create_async_engine(database_url, pool_pre_ping=True)

    async def close(self) -> None:
        await self._engine.dispose()

    @staticmethod
    async def _set_rls_user(conn: Any, user_id: str) -> None:
        await conn.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": user_id},
        )

    @staticmethod
    async def _set_rls_session_hash(conn: Any, session_hash: str) -> None:
        await conn.execute(
            text("SELECT set_config('app.current_session_hash', :shash, true)"),
            {"shash": session_hash},
        )

    async def create_user(self, *, email: str, password_hash: str) -> UserRecord | None:
        normalized = email.strip().lower()
        uid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.users (user_id, email)
                    VALUES (CAST(:uid AS uuid), :email)
                    ON CONFLICT (email) DO NOTHING
                    RETURNING user_id::text, email, email_verified, is_active, created_at
                    """
                ),
                {"uid": uid, "email": normalized},
            )
            row = res.mappings().first()
            if row is None:
                return None
            await conn.execute(
                text(
                    """
                    INSERT INTO app.user_credentials (user_id, password_hash)
                    VALUES (CAST(:uid AS uuid), :phash)
                    """
                ),
                {"uid": uid, "phash": password_hash},
            )
            return UserRecord(
                user_id=row["user_id"],
                email=row["email"],
                email_verified=row["email_verified"],
                is_active=row["is_active"],
                password_hash=password_hash,
                created_at=row["created_at"],
            )

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        normalized = email.strip().lower()
        async with self._engine.connect() as conn:
            res = await conn.execute(
                text(
                    """
                    SELECT u.user_id::text, u.email, u.email_verified, u.is_active,
                           u.created_at, c.password_hash
                    FROM app.users u
                    JOIN app.user_credentials c ON c.user_id = u.user_id
                    WHERE u.email = :email
                    """
                ),
                {"email": normalized},
            )
            row = res.mappings().first()
            if row is None:
                return None
            return UserRecord(
                user_id=row["user_id"],
                email=row["email"],
                email_verified=row["email_verified"],
                is_active=row["is_active"],
                password_hash=row["password_hash"],
                created_at=row["created_at"],
            )

    async def get_user_by_id(self, user_id: str) -> UserRecord | None:
        async with self._engine.connect() as conn:
            res = await conn.execute(
                text(
                    """
                    SELECT u.user_id::text, u.email, u.email_verified, u.is_active,
                           u.created_at, c.password_hash
                    FROM app.users u
                    JOIN app.user_credentials c ON c.user_id = u.user_id
                    WHERE u.user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id},
            )
            row = res.mappings().first()
            if row is None:
                return None
            return UserRecord(
                user_id=row["user_id"],
                email=row["email"],
                email_verified=row["email_verified"],
                is_active=row["is_active"],
                password_hash=row["password_hash"],
                created_at=row["created_at"],
            )

    async def mark_email_verified(self, user_id: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.users SET email_verified = true, updated_at = now() "
                    "WHERE user_id = CAST(:uid AS uuid)"
                ),
                {"uid": user_id},
            )

    async def set_user_active(self, *, user_id: str, is_active: bool) -> UserRecord | None:
        async with self._engine.begin() as conn:
            res = await conn.execute(
                text(
                    """
                    UPDATE app.users
                    SET is_active = :active, updated_at = now()
                    WHERE user_id = CAST(:uid AS uuid)
                    RETURNING user_id::text, email, email_verified, is_active, created_at
                    """
                ),
                {"uid": user_id, "active": is_active},
            )
            row = res.mappings().first()
            if row is None:
                return None
            return UserRecord(
                user_id=row["user_id"],
                email=row["email"],
                email_verified=row["email_verified"],
                is_active=row["is_active"],
                password_hash="",
                created_at=row["created_at"],
            )

    async def delete_user_account(self, user_id: str) -> bool:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text("DELETE FROM app.users WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            return int(res.rowcount or 0) > 0

    async def update_password_hash(self, *, user_id: str, password_hash: str) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE app.user_credentials SET password_hash = :phash, updated_at = now() "
                    "WHERE user_id = CAST(:uid AS uuid)"
                ),
                {"uid": user_id, "phash": password_hash},
            )

    async def create_verification_token(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO app.email_verification_tokens (
                        token_id, user_id, token_hash, expires_at
                    )
                    VALUES (CAST(:tid AS uuid), CAST(:uid AS uuid), :thash, :exp)
                    """
                ),
                {"tid": str(uuid.uuid4()), "uid": user_id, "thash": token_hash, "exp": expires_at},
            )

    async def consume_verification_token(self, token_hash: str) -> str | None:
        async with self._engine.begin() as conn:
            res = await conn.execute(
                text(
                    """
                    UPDATE app.email_verification_tokens
                    SET used_at = now()
                    WHERE token_hash = :thash
                      AND used_at IS NULL
                      AND expires_at > now()
                    RETURNING user_id::text
                    """
                ),
                {"thash": token_hash},
            )
            row = res.first()
            return str(row[0]) if row else None

    async def create_reset_token(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO app.password_reset_tokens (
                        token_id, user_id, token_hash, expires_at
                    )
                    VALUES (CAST(:tid AS uuid), CAST(:uid AS uuid), :thash, :exp)
                    """
                ),
                {"tid": str(uuid.uuid4()), "uid": user_id, "thash": token_hash, "exp": expires_at},
            )

    async def consume_reset_token(self, token_hash: str) -> str | None:
        async with self._engine.begin() as conn:
            res = await conn.execute(
                text(
                    """
                    UPDATE app.password_reset_tokens
                    SET used_at = now()
                    WHERE token_hash = :thash
                      AND used_at IS NULL
                      AND expires_at > now()
                    RETURNING user_id::text
                    """
                ),
                {"thash": token_hash},
            )
            row = res.first()
            return str(row[0]) if row else None

    async def upsert_totp_secret(
        self,
        *,
        user_id: str,
        encrypted_secret: bytes,
        nonce: bytes,
    ) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    INSERT INTO app.totp_secrets (user_id, encrypted_secret, nonce, enabled)
                    VALUES (CAST(:uid AS uuid), :enc, :nonce, false)
                    ON CONFLICT (user_id) DO UPDATE SET
                        encrypted_secret = EXCLUDED.encrypted_secret,
                        nonce = EXCLUDED.nonce,
                        enabled = false,
                        verified_at = NULL
                    """
                ),
                {"uid": user_id, "enc": encrypted_secret, "nonce": nonce},
            )

    async def get_totp_secret(self, user_id: str) -> TotpSecretRecord | None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT user_id::text, encrypted_secret, nonce, enabled, verified_at
                    FROM app.totp_secrets
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id},
            )
            row = res.mappings().first()
            if row is None:
                return None
            return TotpSecretRecord(
                user_id=row["user_id"],
                encrypted_secret=bytes(row["encrypted_secret"]),
                nonce=bytes(row["nonce"]),
                enabled=bool(row["enabled"]),
                verified_at=row["verified_at"],
            )

    async def set_totp_enabled(self, *, user_id: str, enabled: bool) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    UPDATE app.totp_secrets
                    SET enabled = :en,
                        verified_at = CASE WHEN :en THEN now() ELSE verified_at END
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id, "en": enabled},
            )

    async def delete_totp_secret(self, user_id: str) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text("DELETE FROM app.totp_secrets WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )

    async def insert_passkey(
        self,
        *,
        user_id: str,
        credential_id: bytes,
        public_key: bytes,
        sign_count: int,
        label: str,
    ) -> PasskeyRecord:
        pid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.passkeys (
                        passkey_id, user_id, credential_id, public_key, sign_count, label
                    )
                    VALUES (CAST(:pid AS uuid), CAST(:uid AS uuid), :cid, :pk, :sc, :lbl)
                    RETURNING passkey_id::text, user_id::text, credential_id, public_key,
                              sign_count, label, created_at, last_used_at
                    """
                ),
                {
                    "pid": pid,
                    "uid": user_id,
                    "cid": credential_id,
                    "pk": public_key,
                    "sc": sign_count,
                    "lbl": label,
                },
            )
            row = res.mappings().one()
            return PasskeyRecord(
                passkey_id=row["passkey_id"],
                user_id=row["user_id"],
                credential_id=bytes(row["credential_id"]),
                public_key=bytes(row["public_key"]),
                sign_count=int(row["sign_count"]),
                label=row["label"],
                created_at=row["created_at"],
                last_used_at=row["last_used_at"],
            )

    async def list_passkeys(self, user_id: str) -> list[PasskeyRecord]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT passkey_id::text, user_id::text, credential_id, public_key,
                           sign_count, label, created_at, last_used_at
                    FROM app.passkeys
                    WHERE user_id = CAST(:uid AS uuid)
                    ORDER BY created_at DESC
                    """
                ),
                {"uid": user_id},
            )
            return [
                PasskeyRecord(
                    passkey_id=r["passkey_id"],
                    user_id=r["user_id"],
                    credential_id=bytes(r["credential_id"]),
                    public_key=bytes(r["public_key"]),
                    sign_count=int(r["sign_count"]),
                    label=r["label"],
                    created_at=r["created_at"],
                    last_used_at=r["last_used_at"],
                )
                for r in res.mappings().all()
            ]

    async def get_passkey_by_credential_id(self, credential_id: bytes) -> PasskeyRecord | None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text("SELECT set_config('app.current_credential_id_hex', :chex, true)"),
                {"chex": credential_id.hex()},
            )
            res = await conn.execute(
                text(
                    """
                    SELECT passkey_id::text, user_id::text, credential_id, public_key,
                           sign_count, label, created_at, last_used_at
                    FROM app.passkeys
                    WHERE credential_id = :cid
                    """
                ),
                {"cid": credential_id},
            )
            r = res.mappings().first()
            if r is None:
                return None
            return PasskeyRecord(
                passkey_id=r["passkey_id"],
                user_id=r["user_id"],
                credential_id=bytes(r["credential_id"]),
                public_key=bytes(r["public_key"]),
                sign_count=int(r["sign_count"]),
                label=r["label"],
                created_at=r["created_at"],
                last_used_at=r["last_used_at"],
            )

    async def update_passkey_sign_count(
        self, *, user_id: str, passkey_id: str, sign_count: int
    ) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    UPDATE app.passkeys
                    SET sign_count = :sc,
                        last_used_at = now()
                    WHERE passkey_id = CAST(:pid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {"sc": sign_count, "pid": passkey_id, "uid": user_id},
            )

    async def delete_passkey(self, *, user_id: str, passkey_id: str) -> bool:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    DELETE FROM app.passkeys
                    WHERE passkey_id = CAST(:pid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {"pid": passkey_id, "uid": user_id},
            )
            return bool(res.rowcount and res.rowcount > 0)

    async def create_session(
        self,
        *,
        user_id: str,
        session_id_hash: str,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
    ) -> SessionRecord:
        sid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.sessions (
                        session_id, session_id_hash, user_id, mfa_verified,
                        user_agent, ip_address, expires_at
                    )
                    VALUES (
                        CAST(:sid AS uuid), :shash, CAST(:uid AS uuid), :mfa,
                        :ua, :ip, :exp
                    )
                    RETURNING session_id::text, session_id_hash, user_id::text, mfa_verified,
                              user_agent, ip_address, created_at, last_seen_at,
                              expires_at, revoked_at
                    """
                ),
                {
                    "sid": sid,
                    "shash": session_id_hash,
                    "uid": user_id,
                    "mfa": mfa_verified,
                    "ua": user_agent,
                    "ip": ip_address,
                    "exp": expires_at,
                },
            )
            r = res.mappings().one()
            return SessionRecord(
                session_id=r["session_id"],
                session_id_hash=r["session_id_hash"],
                user_id=r["user_id"],
                mfa_verified=bool(r["mfa_verified"]),
                user_agent=r["user_agent"],
                ip_address=r["ip_address"],
                created_at=r["created_at"],
                last_seen_at=r["last_seen_at"],
                expires_at=r["expires_at"],
                revoked_at=r["revoked_at"],
            )

    async def get_session_by_hash(self, session_id_hash: str) -> SessionRecord | None:
        async with self._engine.begin() as conn:
            await self._set_rls_session_hash(conn, session_id_hash)
            res = await conn.execute(
                text(
                    """
                    SELECT session_id::text, session_id_hash, user_id::text, mfa_verified,
                           user_agent, ip_address, created_at, last_seen_at, expires_at, revoked_at
                    FROM app.sessions
                    WHERE session_id_hash = :shash
                    """
                ),
                {"shash": session_id_hash},
            )
            r = res.mappings().first()
            if r is None:
                return None
            return SessionRecord(
                session_id=r["session_id"],
                session_id_hash=r["session_id_hash"],
                user_id=r["user_id"],
                mfa_verified=bool(r["mfa_verified"]),
                user_agent=r["user_agent"],
                ip_address=r["ip_address"],
                created_at=r["created_at"],
                last_seen_at=r["last_seen_at"],
                expires_at=r["expires_at"],
                revoked_at=r["revoked_at"],
            )

    async def touch_session(self, *, session_id: str, user_id: str) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    "UPDATE app.sessions SET last_seen_at = now() "
                    "WHERE session_id = CAST(:sid AS uuid) AND user_id = CAST(:uid AS uuid)"
                ),
                {"sid": session_id, "uid": user_id},
            )

    async def revoke_session(self, *, session_id: str, user_id: str) -> bool:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE app.sessions
                    SET revoked_at = now()
                    WHERE session_id = CAST(:sid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                      AND revoked_at IS NULL
                    """
                ),
                {"sid": session_id, "uid": user_id},
            )
            return bool(res.rowcount and res.rowcount > 0)

    async def revoke_all_sessions(self, user_id: str) -> int:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE app.sessions
                    SET revoked_at = now()
                    WHERE user_id = CAST(:uid AS uuid)
                      AND revoked_at IS NULL
                    """
                ),
                {"uid": user_id},
            )
            return int(res.rowcount or 0)

    async def list_sessions(self, user_id: str) -> list[SessionRecord]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT session_id::text, session_id_hash, user_id::text, mfa_verified,
                           user_agent, ip_address, created_at, last_seen_at, expires_at, revoked_at
                    FROM app.sessions
                    WHERE user_id = CAST(:uid AS uuid)
                      AND revoked_at IS NULL
                      AND expires_at > now()
                    ORDER BY created_at DESC
                    """
                ),
                {"uid": user_id},
            )
            return [
                SessionRecord(
                    session_id=r["session_id"],
                    session_id_hash=r["session_id_hash"],
                    user_id=r["user_id"],
                    mfa_verified=bool(r["mfa_verified"]),
                    user_agent=r["user_agent"],
                    ip_address=r["ip_address"],
                    created_at=r["created_at"],
                    last_seen_at=r["last_seen_at"],
                    expires_at=r["expires_at"],
                    revoked_at=r["revoked_at"],
                )
                for r in res.mappings().all()
            ]

    async def rotate_session(
        self,
        *,
        old_session_id: str,
        user_id: str,
        new_session_id_hash: str,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
    ) -> SessionRecord:
        new_sid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    UPDATE app.sessions
                    SET revoked_at = now()
                    WHERE session_id = CAST(:old_sid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {"old_sid": old_session_id, "uid": user_id},
            )
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.sessions (
                        session_id, session_id_hash, user_id, mfa_verified,
                        user_agent, ip_address, expires_at
                    )
                    VALUES (
                        CAST(:sid AS uuid), :shash, CAST(:uid AS uuid), :mfa,
                        :ua, :ip, :exp
                    )
                    RETURNING session_id::text, session_id_hash, user_id::text, mfa_verified,
                              user_agent, ip_address, created_at, last_seen_at,
                              expires_at, revoked_at
                    """
                ),
                {
                    "sid": new_sid,
                    "shash": new_session_id_hash,
                    "uid": user_id,
                    "mfa": mfa_verified,
                    "ua": user_agent,
                    "ip": ip_address,
                    "exp": expires_at,
                },
            )
            r = res.mappings().one()
            return SessionRecord(
                session_id=r["session_id"],
                session_id_hash=r["session_id_hash"],
                user_id=r["user_id"],
                mfa_verified=bool(r["mfa_verified"]),
                user_agent=r["user_agent"],
                ip_address=r["ip_address"],
                created_at=r["created_at"],
                last_seen_at=r["last_seen_at"],
                expires_at=r["expires_at"],
                revoked_at=r["revoked_at"],
            )

    async def create_reauth_grant(
        self,
        *,
        user_id: str,
        session_id: str,
        grant_token_hash: str,
        method: str,
        expires_at: datetime,
    ) -> ReauthGrantRecord:
        gid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.reauth_grants (
                        grant_id, grant_token_hash, user_id, session_id, method, expires_at
                    )
                    VALUES (
                        CAST(:gid AS uuid), :ghash, CAST(:uid AS uuid), CAST(:sid AS uuid),
                        :method, :exp
                    )
                    RETURNING grant_id::text, grant_token_hash, user_id::text, session_id::text,
                              method, expires_at, consumed_at
                    """
                ),
                {
                    "gid": gid,
                    "ghash": grant_token_hash,
                    "uid": user_id,
                    "sid": session_id,
                    "method": method,
                    "exp": expires_at,
                },
            )
            r = res.mappings().one()
            return ReauthGrantRecord(
                grant_id=r["grant_id"],
                grant_token_hash=r["grant_token_hash"],
                user_id=r["user_id"],
                session_id=r["session_id"],
                method=r["method"],
                expires_at=r["expires_at"],
                consumed_at=r["consumed_at"],
            )

    async def get_valid_reauth_grant(
        self,
        *,
        user_id: str,
        session_id: str,
        grant_token_hash: str,
    ) -> ReauthGrantRecord | None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT grant_id::text, grant_token_hash, user_id::text, session_id::text,
                           method, expires_at, consumed_at
                    FROM app.reauth_grants
                    WHERE grant_token_hash = :ghash
                      AND user_id = CAST(:uid AS uuid)
                      AND session_id = CAST(:sid AS uuid)
                      AND expires_at > now()
                    """
                ),
                {"ghash": grant_token_hash, "uid": user_id, "sid": session_id},
            )
            r = res.mappings().first()
            if r is None:
                return None
            return ReauthGrantRecord(
                grant_id=r["grant_id"],
                grant_token_hash=r["grant_token_hash"],
                user_id=r["user_id"],
                session_id=r["session_id"],
                method=r["method"],
                expires_at=r["expires_at"],
                consumed_at=r["consumed_at"],
            )

    async def list_key_metadata(self, user_id: str) -> list[KeyMetadataRecord]:
        # web_role has SELECT ONLY on vault.key_metadata (backed by FORCE ROW LEVEL SECURITY)
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT key_id::text, user_id::text, provider_id, masked_preview,
                           fingerprint, status, created_at
                    FROM vault.key_metadata
                    WHERE user_id = CAST(:uid AS uuid)
                      AND status != 'deleted'
                    ORDER BY created_at DESC
                    """
                ),
                {"uid": user_id},
            )
            return [
                KeyMetadataRecord(
                    key_id=r["key_id"],
                    user_id=r["user_id"],
                    provider_id=r["provider_id"],
                    masked_preview=r["masked_preview"],
                    fingerprint=r["fingerprint"],
                    status=r["status"],
                    created_at=r["created_at"],
                )
                for r in res.mappings().all()
            ]


class InMemoryAuthRepository:
    """In-memory repository mirroring Postgres constraints and RLS isolation for unit tests."""

    def __init__(self, metadata_source: Any | None = None) -> None:
        self.users: dict[str, UserRecord] = {}
        self.users_by_email: dict[str, str] = {}
        self.totp_secrets: dict[str, TotpSecretRecord] = {}
        self.passkeys: dict[str, PasskeyRecord] = {}
        self.sessions: dict[str, SessionRecord] = {}
        self.sessions_by_hash: dict[str, str] = {}
        self.reauth_grants: dict[str, ReauthGrantRecord] = {}
        self.verification_tokens: dict[str, TokenRecord] = {}
        self.reset_tokens: dict[str, TokenRecord] = {}
        self._metadata_source = metadata_source

    async def create_user(self, *, email: str, password_hash: str) -> UserRecord | None:
        normalized = email.strip().lower()
        if normalized in self.users_by_email:
            return None
        uid = str(uuid.uuid4())
        rec = UserRecord(
            user_id=uid,
            email=normalized,
            email_verified=False,
            is_active=True,
            is_ops=False,
            password_hash=password_hash,
            created_at=datetime.now(UTC),
        )
        self.users[uid] = rec
        self.users_by_email[normalized] = uid
        return rec

    async def get_user_by_email(self, email: str) -> UserRecord | None:
        uid = self.users_by_email.get(email.strip().lower())
        return self.users.get(uid) if uid else None

    async def get_user_by_id(self, user_id: str) -> UserRecord | None:
        return self.users.get(user_id)

    async def mark_email_verified(self, user_id: str) -> None:
        if user_id in self.users:
            self.users[user_id].email_verified = True

    async def update_password_hash(self, *, user_id: str, password_hash: str) -> None:
        if user_id in self.users:
            self.users[user_id].password_hash = password_hash

    async def create_verification_token(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        self.verification_tokens[token_hash] = TokenRecord(
            token_id=str(uuid.uuid4()),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            used_at=None,
        )

    async def consume_verification_token(self, token_hash: str) -> str | None:
        rec = self.verification_tokens.get(token_hash)
        now = datetime.now(UTC)
        if rec is None or rec.used_at is not None or rec.expires_at <= now:
            return None
        rec.used_at = now
        return rec.user_id

    async def create_reset_token(
        self,
        *,
        user_id: str,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        self.reset_tokens[token_hash] = TokenRecord(
            token_id=str(uuid.uuid4()),
            user_id=user_id,
            token_hash=token_hash,
            expires_at=expires_at,
            used_at=None,
        )

    async def consume_reset_token(self, token_hash: str) -> str | None:
        rec = self.reset_tokens.get(token_hash)
        now = datetime.now(UTC)
        if rec is None or rec.used_at is not None or rec.expires_at <= now:
            return None
        rec.used_at = now
        return rec.user_id

    async def upsert_totp_secret(
        self,
        *,
        user_id: str,
        encrypted_secret: bytes,
        nonce: bytes,
    ) -> None:
        self.totp_secrets[user_id] = TotpSecretRecord(
            user_id=user_id,
            encrypted_secret=encrypted_secret,
            nonce=nonce,
            enabled=False,
            verified_at=None,
        )

    async def get_totp_secret(self, user_id: str) -> TotpSecretRecord | None:
        return self.totp_secrets.get(user_id)

    async def set_totp_enabled(self, *, user_id: str, enabled: bool) -> None:
        rec = self.totp_secrets.get(user_id)
        if rec is not None:
            rec.enabled = enabled
            if enabled:
                rec.verified_at = datetime.now(UTC)

    async def delete_totp_secret(self, user_id: str) -> None:
        self.totp_secrets.pop(user_id, None)

    async def insert_passkey(
        self,
        *,
        user_id: str,
        credential_id: bytes,
        public_key: bytes,
        sign_count: int,
        label: str,
    ) -> PasskeyRecord:
        pid = str(uuid.uuid4())
        rec = PasskeyRecord(
            passkey_id=pid,
            user_id=user_id,
            credential_id=credential_id,
            public_key=public_key,
            sign_count=sign_count,
            label=label,
            created_at=datetime.now(UTC),
            last_used_at=None,
        )
        self.passkeys[pid] = rec
        return rec

    async def list_passkeys(self, user_id: str) -> list[PasskeyRecord]:
        return [p for p in self.passkeys.values() if p.user_id == user_id]

    async def get_passkey_by_credential_id(self, credential_id: bytes) -> PasskeyRecord | None:
        for p in self.passkeys.values():
            if p.credential_id == credential_id:
                return p
        return None

    async def update_passkey_sign_count(
        self, *, user_id: str, passkey_id: str, sign_count: int
    ) -> None:
        rec = self.passkeys.get(passkey_id)
        if rec is not None and rec.user_id == user_id:
            rec.sign_count = sign_count
            rec.last_used_at = datetime.now(UTC)

    async def delete_passkey(self, *, user_id: str, passkey_id: str) -> bool:
        rec = self.passkeys.get(passkey_id)
        if rec is None or rec.user_id != user_id:
            return False
        del self.passkeys[passkey_id]
        return True

    async def create_session(
        self,
        *,
        user_id: str,
        session_id_hash: str,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
    ) -> SessionRecord:
        now = datetime.now(UTC)
        sid = str(uuid.uuid4())
        rec = SessionRecord(
            session_id=sid,
            session_id_hash=session_id_hash,
            user_id=user_id,
            mfa_verified=mfa_verified,
            user_agent=user_agent,
            ip_address=ip_address,
            created_at=now,
            last_seen_at=now,
            expires_at=expires_at,
            revoked_at=None,
        )
        self.sessions[sid] = rec
        self.sessions_by_hash[session_id_hash] = sid
        return rec

    async def get_session_by_hash(self, session_id_hash: str) -> SessionRecord | None:
        sid = self.sessions_by_hash.get(session_id_hash)
        return self.sessions.get(sid) if sid else None

    async def touch_session(self, *, session_id: str, user_id: str) -> None:
        rec = self.sessions.get(session_id)
        if rec is not None and rec.user_id == user_id:
            rec.last_seen_at = datetime.now(UTC)

    async def revoke_session(self, *, session_id: str, user_id: str) -> bool:
        rec = self.sessions.get(session_id)
        if rec is None or rec.user_id != user_id or rec.revoked_at is not None:
            return False
        rec.revoked_at = datetime.now(UTC)
        return True

    async def revoke_all_sessions(self, user_id: str) -> int:
        now = datetime.now(UTC)
        count = 0
        for s in self.sessions.values():
            if s.user_id == user_id and s.revoked_at is None:
                s.revoked_at = now
                count += 1
        return count

    async def list_sessions(self, user_id: str) -> list[SessionRecord]:
        now = datetime.now(UTC)
        return [
            s
            for s in self.sessions.values()
            if s.user_id == user_id and s.revoked_at is None and s.expires_at > now
        ]

    async def rotate_session(
        self,
        *,
        old_session_id: str,
        user_id: str,
        new_session_id_hash: str,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
    ) -> SessionRecord:
        await self.revoke_session(session_id=old_session_id, user_id=user_id)
        return await self.create_session(
            user_id=user_id,
            session_id_hash=new_session_id_hash,
            mfa_verified=mfa_verified,
            user_agent=user_agent,
            ip_address=ip_address,
            expires_at=expires_at,
        )

    async def create_reauth_grant(
        self,
        *,
        user_id: str,
        session_id: str,
        grant_token_hash: str,
        method: str,
        expires_at: datetime,
    ) -> ReauthGrantRecord:
        gid = str(uuid.uuid4())
        rec = ReauthGrantRecord(
            grant_id=gid,
            grant_token_hash=grant_token_hash,
            user_id=user_id,
            session_id=session_id,
            method=method,
            expires_at=expires_at,
            consumed_at=None,
        )
        self.reauth_grants[grant_token_hash] = rec
        return rec

    async def get_valid_reauth_grant(
        self,
        *,
        user_id: str,
        session_id: str,
        grant_token_hash: str,
    ) -> ReauthGrantRecord | None:
        rec = self.reauth_grants.get(grant_token_hash)
        now = datetime.now(UTC)
        if (
            rec is None
            or rec.user_id != user_id
            or rec.session_id != session_id
            or rec.expires_at <= now
        ):
            return None
        return rec

    async def list_key_metadata(self, user_id: str) -> list[KeyMetadataRecord]:
        if self._metadata_source is None:
            return []
        rows = [
            KeyMetadataRecord(
                key_id=km.key_id,
                user_id=km.user_id,
                provider_id=km.provider_id,
                masked_preview=km.masked_preview,
                fingerprint=km.fingerprint,
                status=km.status,
                created_at=km.created_at,
            )
            for km in self._metadata_source.key_metadata.values()
            if km.user_id == user_id and km.status != "deleted"
        ]
        return rows

    async def set_user_active(self, *, user_id: str, is_active: bool) -> UserRecord | None:
        user = self.users.get(user_id)
        if user is None:
            return None
        user.is_active = is_active
        return user

    async def delete_user_account(self, user_id: str) -> bool:
        user = self.users.pop(user_id, None)
        if user is None:
            return False
        self.users_by_email.pop(user.email, None)
        self.totp_secrets.pop(user_id, None)
        for pid in [k for k, v in self.passkeys.items() if v.user_id == user_id]:
            self.passkeys.pop(pid, None)
        removed_sids = {k for k, v in self.sessions.items() if v.user_id == user_id}
        for sid in removed_sids:
            self.sessions.pop(sid, None)
        for sh in [k for k, sid in self.sessions_by_hash.items() if sid in removed_sids]:
            self.sessions_by_hash.pop(sh, None)
        for gh in [k for k, v in self.reauth_grants.items() if v.user_id == user_id]:
            self.reauth_grants.pop(gh, None)
        for th in [k for k, v in self.verification_tokens.items() if v.user_id == user_id]:
            self.verification_tokens.pop(th, None)
        for rh in [k for k, v in self.reset_tokens.items() if v.user_id == user_id]:
            self.reset_tokens.pop(rh, None)
        return True


def utc_after(seconds: int) -> datetime:
    return datetime.now(UTC) + timedelta(seconds=seconds)
