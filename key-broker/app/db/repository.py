"""Vault persistence (PostgreSQL RLS + InMemory test double) and BrokerVaultService."""

from __future__ import annotations

import hmac
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.anomaly import DecryptRateMonitor
from app.core.config import KeyRef
from app.core.crypto import (
    compute_fingerprint,
    compute_masked_preview,
    decrypt_api_key,
    encrypt_api_key,
    generate_dek,
)
from app.core.kill_switch import KillSwitchStore
from app.core.kms import KmsProvider
from app.core.secrets import SecretBytes, SecretStr


class VaultError(Exception):
    """Base error raised by Key Broker vault operations."""


class KeyNotFoundError(VaultError):
    """Raised when a key or active user DEK does not exist."""


class ProviderMismatchError(VaultError):
    """Raised when unwrap-for-call provider_id does not match the stored key row."""


class KeyInactiveError(VaultError):
    """Raised when a key is not active."""


class KillSwitchActiveError(VaultError):
    """Raised when KEY_BROKER_KILL_SWITCH halts operations."""


@dataclass
class UserDekRow:
    user_id: str
    wrapped_dek: bytes | None
    key_version: int
    dek_version: int
    created_at: datetime
    shredded_at: datetime | None


@dataclass
class VaultKeyRow:
    key_id: str
    user_id: str
    provider_id: str
    ciphertext: bytes
    nonce: bytes
    key_version: int
    dek_version: int
    created_at: datetime
    updated_at: datetime


@dataclass
class KeyMetadataRow:
    key_id: str
    user_id: str
    provider_id: str
    masked_preview: str
    fingerprint: str
    status: str
    created_at: datetime


@dataclass
class AuditLogEntry:
    event: str
    user_id: str
    key_id: str | None
    actor: str
    request_id: str
    ts: datetime


class VaultRepository(Protocol):
    """Persistence contract enforced identically by Postgres and InMemory backends."""

    async def get_active_dek(self, user_id: str) -> UserDekRow | None: ...

    async def upsert_active_dek(
        self,
        *,
        user_id: str,
        wrapped_dek: bytes,
        key_version: int,
        dek_version: int,
    ) -> UserDekRow: ...

    async def insert_vault_key(
        self,
        *,
        key_id: str,
        user_id: str,
        provider_id: str,
        ciphertext: bytes,
        nonce: bytes,
        key_version: int,
        dek_version: int,
        masked_preview: str,
        fingerprint: str,
    ) -> None: ...

    async def get_vault_key(
        self,
        *,
        user_id: str,
        key_id: str,
    ) -> tuple[VaultKeyRow, KeyMetadataRow] | None: ...

    async def update_vault_key(
        self,
        *,
        key_id: str,
        user_id: str,
        ciphertext: bytes,
        nonce: bytes,
        key_version: int,
        dek_version: int,
        masked_preview: str,
        fingerprint: str,
    ) -> bool: ...

    async def update_user_key_version_after_rewrap(
        self,
        *,
        user_id: str,
        wrapped_dek: bytes,
        new_key_version: int,
    ) -> None: ...

    async def delete_key(self, *, user_id: str, key_id: str) -> bool: ...

    async def update_key_metadata_status(
        self,
        *,
        user_id: str,
        key_id: str,
        status: str,
    ) -> bool: ...

    async def shred_user(
        self,
        *,
        user_id: str,
        actor: str,
        request_id: str,
    ) -> int: ...

    async def append_audit(
        self,
        *,
        event: str,
        user_id: str,
        key_id: str | None,
        actor: str,
        request_id: str,
    ) -> None: ...

    async def list_user_audit(self, user_id: str) -> list[AuditLogEntry]: ...


class PostgresVaultRepository:
    """Async PostgreSQL vault repository operating strictly under broker_role + RLS."""

    def __init__(self, database_url: str) -> None:
        self._engine: AsyncEngine = create_async_engine(database_url, pool_pre_ping=True)

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    async def close(self) -> None:
        await self._engine.dispose()

    @staticmethod
    async def _set_rls_user(conn: Any, user_id: str) -> None:
        await conn.execute(
            text("SELECT set_config('app.current_user_id', :uid, true)"),
            {"uid": user_id},
        )

    async def get_active_dek(self, user_id: str) -> UserDekRow | None:
        async with self._engine.connect() as conn:
            res = await conn.execute(
                text(
                    """
                    SELECT user_id::text, wrapped_dek, key_version, dek_version,
                           created_at, shredded_at
                    FROM vault.user_deks
                    WHERE user_id = CAST(:uid AS uuid)
                      AND shredded_at IS NULL
                      AND wrapped_dek IS NOT NULL
                    """
                ),
                {"uid": user_id},
            )
            row = res.mappings().first()
            if row is None:
                return None
            return UserDekRow(
                user_id=row["user_id"],
                wrapped_dek=bytes(row["wrapped_dek"]),
                key_version=row["key_version"],
                dek_version=row["dek_version"],
                created_at=row["created_at"],
                shredded_at=row["shredded_at"],
            )

    async def upsert_active_dek(
        self,
        *,
        user_id: str,
        wrapped_dek: bytes,
        key_version: int,
        dek_version: int,
    ) -> UserDekRow:
        async with self._engine.begin() as conn:
            res = await conn.execute(
                text(
                    """
                    INSERT INTO vault.user_deks (
                        user_id, wrapped_dek, key_version, dek_version, shredded_at
                    )
                    VALUES (CAST(:uid AS uuid), :wdek, :kv, :dv, NULL)
                    ON CONFLICT (user_id) DO UPDATE SET
                        wrapped_dek = EXCLUDED.wrapped_dek,
                        key_version = EXCLUDED.key_version,
                        dek_version = vault.user_deks.dek_version + 1,
                        shredded_at = NULL
                    RETURNING user_id::text, wrapped_dek, key_version, dek_version,
                              created_at, shredded_at
                    """
                ),
                {"uid": user_id, "wdek": wrapped_dek, "kv": key_version, "dv": dek_version},
            )
            row = res.mappings().one()
            return UserDekRow(
                user_id=row["user_id"],
                wrapped_dek=bytes(row["wrapped_dek"]),
                key_version=row["key_version"],
                dek_version=row["dek_version"],
                created_at=row["created_at"],
                shredded_at=row["shredded_at"],
            )

    async def insert_vault_key(
        self,
        *,
        key_id: str,
        user_id: str,
        provider_id: str,
        ciphertext: bytes,
        nonce: bytes,
        key_version: int,
        dek_version: int,
        masked_preview: str,
        fingerprint: str,
    ) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    INSERT INTO vault.vault_keys (
                        key_id, user_id, provider_id, ciphertext, nonce, key_version, dek_version
                    )
                    VALUES (
                        CAST(:kid AS uuid), CAST(:uid AS uuid), :pid, :ct, :nonce, :kv, :dv
                    )
                    """
                ),
                {
                    "kid": key_id,
                    "uid": user_id,
                    "pid": provider_id,
                    "ct": ciphertext,
                    "nonce": nonce,
                    "kv": key_version,
                    "dv": dek_version,
                },
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO vault.key_metadata (
                        key_id, user_id, provider_id, masked_preview, fingerprint, status
                    )
                    VALUES (
                        CAST(:kid AS uuid), CAST(:uid AS uuid), :pid, :mask, :fp, 'active'
                    )
                    """
                ),
                {
                    "kid": key_id,
                    "uid": user_id,
                    "pid": provider_id,
                    "mask": masked_preview,
                    "fp": fingerprint,
                },
            )

    async def get_vault_key(
        self,
        *,
        user_id: str,
        key_id: str,
    ) -> tuple[VaultKeyRow, KeyMetadataRow] | None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT vk.key_id::text, vk.user_id::text, vk.provider_id,
                           vk.ciphertext, vk.nonce, vk.key_version, vk.dek_version,
                           vk.created_at, vk.updated_at,
                           km.masked_preview, km.fingerprint, km.status,
                           km.created_at AS meta_created_at
                    FROM vault.vault_keys vk
                    JOIN vault.key_metadata km ON km.key_id = vk.key_id
                    WHERE vk.key_id = CAST(:kid AS uuid)
                      AND vk.user_id = CAST(:uid AS uuid)
                    """
                ),
                {"kid": key_id, "uid": user_id},
            )
            row = res.mappings().first()
            if row is None:
                return None
            return (
                VaultKeyRow(
                    key_id=row["key_id"],
                    user_id=row["user_id"],
                    provider_id=row["provider_id"],
                    ciphertext=bytes(row["ciphertext"]),
                    nonce=bytes(row["nonce"]),
                    key_version=row["key_version"],
                    dek_version=row["dek_version"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                ),
                KeyMetadataRow(
                    key_id=row["key_id"],
                    user_id=row["user_id"],
                    provider_id=row["provider_id"],
                    masked_preview=row["masked_preview"],
                    fingerprint=row["fingerprint"],
                    status=row["status"],
                    created_at=row["meta_created_at"],
                ),
            )

    async def update_vault_key(
        self,
        *,
        key_id: str,
        user_id: str,
        ciphertext: bytes,
        nonce: bytes,
        key_version: int,
        dek_version: int,
        masked_preview: str,
        fingerprint: str,
    ) -> bool:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE vault.vault_keys
                    SET ciphertext = :ct,
                        nonce = :nonce,
                        key_version = :kv,
                        dek_version = :dv,
                        updated_at = now()
                    WHERE key_id = CAST(:kid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {
                    "ct": ciphertext,
                    "nonce": nonce,
                    "kv": key_version,
                    "dv": dek_version,
                    "kid": key_id,
                    "uid": user_id,
                },
            )
            if res.rowcount == 0:
                return False
            await conn.execute(
                text(
                    """
                    UPDATE vault.key_metadata
                    SET masked_preview = :mask,
                        fingerprint = :fp,
                        status = 'active'
                    WHERE key_id = CAST(:kid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {"mask": masked_preview, "fp": fingerprint, "kid": key_id, "uid": user_id},
            )
            return True

    async def update_user_key_version_after_rewrap(
        self,
        *,
        user_id: str,
        wrapped_dek: bytes,
        new_key_version: int,
    ) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    UPDATE vault.user_deks
                    SET wrapped_dek = :wdek,
                        key_version = :kv
                    WHERE user_id = CAST(:uid AS uuid)
                      AND shredded_at IS NULL
                    """
                ),
                {"wdek": wrapped_dek, "kv": new_key_version, "uid": user_id},
            )
            await conn.execute(
                text(
                    """
                    UPDATE vault.vault_keys
                    SET key_version = :kv,
                        updated_at = now()
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"kv": new_key_version, "uid": user_id},
            )

    async def delete_key(self, *, user_id: str, key_id: str) -> bool:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    DELETE FROM vault.vault_keys
                    WHERE key_id = CAST(:kid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {"kid": key_id, "uid": user_id},
            )
            if res.rowcount == 0:
                return False
            await conn.execute(
                text(
                    """
                    UPDATE vault.key_metadata
                    SET status = 'deleted'
                    WHERE key_id = CAST(:kid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                    """
                ),
                {"kid": key_id, "uid": user_id},
            )
            return True

    async def update_key_metadata_status(
        self,
        *,
        user_id: str,
        key_id: str,
        status: str,
    ) -> bool:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE vault.key_metadata
                    SET status = :st
                    WHERE key_id = CAST(:kid AS uuid)
                      AND user_id = CAST(:uid AS uuid)
                      AND status != 'deleted'
                    """
                ),
                {"st": status, "kid": key_id, "uid": user_id},
            )
            return bool(res.rowcount and res.rowcount > 0)

    async def shred_user(
        self,
        *,
        user_id: str,
        actor: str,
        request_id: str,
    ) -> int:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text("DELETE FROM vault.vault_keys WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            deleted_count = int(res.rowcount or 0)
            await conn.execute(
                text(
                    """
                    UPDATE vault.user_deks
                    SET wrapped_dek = NULL,
                        shredded_at = now()
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id},
            )
            await conn.execute(
                text(
                    """
                    UPDATE vault.key_metadata
                    SET status = 'deleted'
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id},
            )
            await conn.execute(
                text(
                    """
                    INSERT INTO vault.key_audit_log (event, user_id, key_id, actor, request_id)
                    VALUES ('shred', CAST(:uid AS uuid), NULL, :actor, :req_id)
                    """
                ),
                {"uid": user_id, "actor": actor, "req_id": request_id},
            )
            return deleted_count

    async def append_audit(
        self,
        *,
        event: str,
        user_id: str,
        key_id: str | None,
        actor: str,
        request_id: str,
    ) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    """
                    INSERT INTO vault.key_audit_log (event, user_id, key_id, actor, request_id)
                    VALUES (:event, CAST(:uid AS uuid), CAST(:kid AS uuid), :actor, :req_id)
                    """
                ),
                {
                    "event": event,
                    "uid": user_id,
                    "kid": key_id,
                    "actor": actor,
                    "req_id": request_id,
                },
            )

    async def list_user_audit(self, user_id: str) -> list[AuditLogEntry]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT event, user_id::text AS user_id, key_id::text AS key_id,
                           actor, request_id, ts
                    FROM vault.key_audit_log
                    WHERE user_id = CAST(:uid AS uuid)
                    ORDER BY ts DESC
                    LIMIT 500
                    """
                ),
                {"uid": user_id},
            )
            return [
                AuditLogEntry(
                    event=str(r.event),
                    user_id=str(r.user_id),
                    key_id=str(r.key_id) if r.key_id is not None else None,
                    actor=str(r.actor),
                    request_id=str(r.request_id),
                    ts=r.ts,
                )
                for r in res.fetchall()
            ]


class InMemoryVaultRepository:
    """In-memory repository mirroring schema constraints, RLS isolation, and append-only log."""

    def __init__(self) -> None:
        self.user_deks: dict[str, UserDekRow] = {}
        self.vault_keys: dict[str, VaultKeyRow] = {}
        self.key_metadata: dict[str, KeyMetadataRow] = {}
        self.audit_log: list[AuditLogEntry] = []

    async def get_active_dek(self, user_id: str) -> UserDekRow | None:
        row = self.user_deks.get(user_id)
        if row is None or row.shredded_at is not None or row.wrapped_dek is None:
            return None
        return row

    async def upsert_active_dek(
        self,
        *,
        user_id: str,
        wrapped_dek: bytes,
        key_version: int,
        dek_version: int,
    ) -> UserDekRow:
        now = datetime.now(UTC)
        existing = self.user_deks.get(user_id)
        created = existing.created_at if existing else now
        effective_dek_version = (existing.dek_version + 1) if existing else dek_version
        row = UserDekRow(
            user_id=user_id,
            wrapped_dek=wrapped_dek,
            key_version=key_version,
            dek_version=effective_dek_version,
            created_at=created,
            shredded_at=None,
        )
        self.user_deks[user_id] = row
        return row

    async def insert_vault_key(
        self,
        *,
        key_id: str,
        user_id: str,
        provider_id: str,
        ciphertext: bytes,
        nonce: bytes,
        key_version: int,
        dek_version: int,
        masked_preview: str,
        fingerprint: str,
    ) -> None:
        now = datetime.now(UTC)
        self.vault_keys[key_id] = VaultKeyRow(
            key_id=key_id,
            user_id=user_id,
            provider_id=provider_id,
            ciphertext=ciphertext,
            nonce=nonce,
            key_version=key_version,
            dek_version=dek_version,
            created_at=now,
            updated_at=now,
        )
        self.key_metadata[key_id] = KeyMetadataRow(
            key_id=key_id,
            user_id=user_id,
            provider_id=provider_id,
            masked_preview=masked_preview,
            fingerprint=fingerprint,
            status="active",
            created_at=now,
        )

    async def get_vault_key(
        self,
        *,
        user_id: str,
        key_id: str,
    ) -> tuple[VaultKeyRow, KeyMetadataRow] | None:
        vk = self.vault_keys.get(key_id)
        km = self.key_metadata.get(key_id)
        if vk is None or km is None or vk.user_id != user_id or km.user_id != user_id:
            return None
        return vk, km

    async def update_vault_key(
        self,
        *,
        key_id: str,
        user_id: str,
        ciphertext: bytes,
        nonce: bytes,
        key_version: int,
        dek_version: int,
        masked_preview: str,
        fingerprint: str,
    ) -> bool:
        vk = self.vault_keys.get(key_id)
        km = self.key_metadata.get(key_id)
        if vk is None or km is None or vk.user_id != user_id:
            return False
        vk.ciphertext = ciphertext
        vk.nonce = nonce
        vk.key_version = key_version
        vk.dek_version = dek_version
        vk.updated_at = datetime.now(UTC)
        km.masked_preview = masked_preview
        km.fingerprint = fingerprint
        km.status = "active"
        return True

    async def update_user_key_version_after_rewrap(
        self,
        *,
        user_id: str,
        wrapped_dek: bytes,
        new_key_version: int,
    ) -> None:
        dek = self.user_deks.get(user_id)
        if dek is not None and dek.shredded_at is None:
            dek.wrapped_dek = wrapped_dek
            dek.key_version = new_key_version
        for vk in self.vault_keys.values():
            if vk.user_id == user_id:
                vk.key_version = new_key_version
                vk.updated_at = datetime.now(UTC)

    async def delete_key(self, *, user_id: str, key_id: str) -> bool:
        vk = self.vault_keys.get(key_id)
        km = self.key_metadata.get(key_id)
        if vk is None or km is None or vk.user_id != user_id:
            return False
        del self.vault_keys[key_id]
        km.status = "deleted"
        return True

    async def update_key_metadata_status(
        self,
        *,
        user_id: str,
        key_id: str,
        status: str,
    ) -> bool:
        km = self.key_metadata.get(key_id)
        if km is None or km.user_id != user_id or km.status == "deleted":
            return False
        km.status = status
        return True

    async def shred_user(
        self,
        *,
        user_id: str,
        actor: str,
        request_id: str,
    ) -> int:
        to_remove = [kid for kid, row in self.vault_keys.items() if row.user_id == user_id]
        for kid in to_remove:
            del self.vault_keys[kid]
        dek = self.user_deks.get(user_id)
        if dek is not None:
            dek.wrapped_dek = None
            dek.shredded_at = datetime.now(UTC)
        for km in self.key_metadata.values():
            if km.user_id == user_id:
                km.status = "deleted"
        self.audit_log.append(
            AuditLogEntry(
                event="shred",
                user_id=user_id,
                key_id=None,
                actor=actor,
                request_id=request_id,
                ts=datetime.now(UTC),
            )
        )
        return len(to_remove)

    async def append_audit(
        self,
        *,
        event: str,
        user_id: str,
        key_id: str | None,
        actor: str,
        request_id: str,
    ) -> None:
        self.audit_log.append(
            AuditLogEntry(
                event=event,
                user_id=user_id,
                key_id=key_id,
                actor=actor,
                request_id=request_id,
                ts=datetime.now(UTC),
            )
        )

    async def list_user_audit(self, user_id: str) -> list[AuditLogEntry]:
        items = [e for e in self.audit_log if e.user_id == user_id]
        items.sort(key=lambda e: e.ts, reverse=True)
        return items[:500]


class BrokerVaultService:
    """Orchestrates KMS envelope encryption, lazy re-wrap, late decrypt, shred, and alerts."""

    def __init__(
        self,
        *,
        repo: VaultRepository,
        kms: KmsProvider,
        key_ref_resolver: Callable[[int | None], KeyRef],
        rate_monitor: DecryptRateMonitor,
        kill_switch_getter: Callable[[], bool],
        kill_switch_store: KillSwitchStore | None = None,
    ) -> None:
        self._repo = repo
        self._kms = kms
        self._resolve_key_ref = key_ref_resolver
        self._rate_monitor = rate_monitor
        self._is_kill_switch_active = kill_switch_getter
        self._kill_switch_store = kill_switch_store

    async def _assert_not_killed(self, *, provider_id: str | None = None) -> None:
        if self._is_kill_switch_active():
            raise KillSwitchActiveError("Key Broker kill-switch is active")
        if self._kill_switch_store is not None:
            ks = await self._kill_switch_store.get_state()
            if ks.is_blocked(provider_id=provider_id):
                raise KillSwitchActiveError("Key Broker kill-switch is active")

    async def _get_or_create_user_dek(self, user_id: str) -> tuple[SecretBytes, int, int]:
        current_ref = self._resolve_key_ref(None)
        existing = await self._repo.get_active_dek(user_id)
        if existing is not None and existing.wrapped_dek is not None:
            old_ref = self._resolve_key_ref(existing.key_version)
            dek = SecretBytes(await self._kms.unwrap(existing.wrapped_dek, old_ref))
            if existing.key_version != current_ref.key_version:
                rewrapped = await self._kms.wrap(dek.get_secret_bytes(), current_ref)
                await self._repo.update_user_key_version_after_rewrap(
                    user_id=user_id,
                    wrapped_dek=rewrapped,
                    new_key_version=current_ref.key_version,
                )
                return dek, current_ref.key_version, existing.dek_version
            return dek, existing.key_version, existing.dek_version

        # First-time DEK creation (or post-shred re-onboarding increments dek_version)
        dek = generate_dek()
        wrapped = await self._kms.wrap(dek.get_secret_bytes(), current_ref)
        dek_version = 1
        row = await self._repo.upsert_active_dek(
            user_id=user_id,
            wrapped_dek=wrapped,
            key_version=current_ref.key_version,
            dek_version=dek_version,
        )
        return dek, row.key_version, row.dek_version

    async def store_key(
        self,
        *,
        user_id: str,
        provider_id: str,
        plaintext: SecretStr,
        actor: str,
        request_id: str,
    ) -> dict[str, Any]:
        await self._assert_not_killed()
        key_id = str(uuid.uuid4())
        dek, key_version, dek_version = await self._get_or_create_user_dek(user_id)
        try:
            ciphertext, nonce = encrypt_api_key(
                dek,
                plaintext,
                user_id=user_id,
                provider_id=provider_id,
                key_id=key_id,
            )
            masked_preview = compute_masked_preview(plaintext)
            fingerprint = compute_fingerprint(plaintext)
        finally:
            dek.clear()

        await self._repo.insert_vault_key(
            key_id=key_id,
            user_id=user_id,
            provider_id=provider_id,
            ciphertext=ciphertext,
            nonce=nonce,
            key_version=key_version,
            dek_version=dek_version,
            masked_preview=masked_preview,
            fingerprint=fingerprint,
        )
        await self._repo.append_audit(
            event="add",
            user_id=user_id,
            key_id=key_id,
            actor=actor,
            request_id=request_id,
        )
        return {
            "key_id": key_id,
            "masked_preview": masked_preview,
            "fingerprint": fingerprint,
            "key_version": key_version,
            "dek_version": dek_version,
        }

    async def replace_key(
        self,
        *,
        user_id: str,
        key_id: str,
        plaintext: SecretStr,
        actor: str,
        request_id: str,
    ) -> dict[str, Any]:
        await self._assert_not_killed()
        pair = await self._repo.get_vault_key(user_id=user_id, key_id=key_id)
        if pair is None:
            raise KeyNotFoundError("Key not found")
        vk, km = pair
        if km.status == "deleted":
            raise KeyNotFoundError("Key not found")

        dek, key_version, dek_version = await self._get_or_create_user_dek(user_id)
        try:
            ciphertext, nonce = encrypt_api_key(
                dek,
                plaintext,
                user_id=user_id,
                provider_id=vk.provider_id,
                key_id=key_id,
            )
            masked_preview = compute_masked_preview(plaintext)
            fingerprint = compute_fingerprint(plaintext)
        finally:
            dek.clear()

        updated = await self._repo.update_vault_key(
            key_id=key_id,
            user_id=user_id,
            ciphertext=ciphertext,
            nonce=nonce,
            key_version=key_version,
            dek_version=dek_version,
            masked_preview=masked_preview,
            fingerprint=fingerprint,
        )
        if not updated:
            raise KeyNotFoundError("Key not found")

        await self._repo.append_audit(
            event="add",
            user_id=user_id,
            key_id=key_id,
            actor=actor,
            request_id=request_id,
        )
        return {
            "key_id": key_id,
            "masked_preview": masked_preview,
            "fingerprint": fingerprint,
            "key_version": key_version,
            "dek_version": dek_version,
        }

    async def unwrap_for_call(
        self,
        *,
        user_id: str,
        key_id: str,
        provider_id: str,
        actor: str,
        request_id: str,
    ) -> dict[str, Any]:
        await self._assert_not_killed(provider_id=provider_id)
        await self._rate_monitor.record_decrypt(user_id=user_id, request_id=request_id)

        pair = await self._repo.get_vault_key(user_id=user_id, key_id=key_id)
        if pair is None:
            raise KeyNotFoundError("Key not found")
        vk, km = pair

        # Verify provider_id matches stored row BEFORE touching KMS or decrypting
        if not hmac.compare_digest(vk.provider_id.encode("utf-8"), provider_id.encode("utf-8")):
            raise ProviderMismatchError("Provider mismatch")
        if km.status != "active":
            raise KeyInactiveError("Key is not active")

        user_dek = await self._repo.get_active_dek(user_id)
        if user_dek is None or user_dek.wrapped_dek is None:
            raise KeyNotFoundError("Active user DEK not found")

        old_ref = self._resolve_key_ref(user_dek.key_version)
        dek = SecretBytes(await self._kms.unwrap(user_dek.wrapped_dek, old_ref))
        try:
            active_key_version = user_dek.key_version
            current_ref = self._resolve_key_ref(None)
            if user_dek.key_version != current_ref.key_version:
                rewrapped = await self._kms.wrap(dek.get_secret_bytes(), current_ref)
                await self._repo.update_user_key_version_after_rewrap(
                    user_id=user_id,
                    wrapped_dek=rewrapped,
                    new_key_version=current_ref.key_version,
                )
                active_key_version = current_ref.key_version

            # Decrypt as late as possible inside unwrap-for-call
            secret_key = decrypt_api_key(
                dek,
                vk.ciphertext,
                vk.nonce,
                user_id=user_id,
                provider_id=vk.provider_id,
                key_id=key_id,
            )
        finally:
            dek.clear()

        await self._repo.append_audit(
            event="decrypt",
            user_id=user_id,
            key_id=key_id,
            actor=actor,
            request_id=request_id,
        )
        return {
            "key_id": key_id,
            "provider_id": vk.provider_id,
            "plaintext": secret_key,
            "key_version": active_key_version,
            "dek_version": vk.dek_version,
        }

    async def delete_key(
        self,
        *,
        user_id: str,
        key_id: str,
        actor: str,
        request_id: str,
    ) -> bool:
        deleted = await self._repo.delete_key(user_id=user_id, key_id=key_id)
        if not deleted:
            raise KeyNotFoundError("Key not found")
        await self._repo.append_audit(
            event="delete",
            user_id=user_id,
            key_id=key_id,
            actor=actor,
            request_id=request_id,
        )
        return True

    async def shred_user(
        self,
        *,
        user_id: str,
        actor: str,
        request_id: str,
    ) -> int:
        return await self._repo.shred_user(
            user_id=user_id,
            actor=actor,
            request_id=request_id,
        )

    async def list_user_audit(self, *, user_id: str) -> list[dict[str, Any]]:
        entries = await self._repo.list_user_audit(user_id)
        return [
            {
                "event": e.event,
                "key_id": e.key_id,
                "actor": e.actor,
                "request_id": e.request_id,
                "ts": e.ts.isoformat(),
            }
            for e in entries
        ]

    async def _record_key_event_outcome(
        self,
        *,
        event: str,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        actor: str,
        request_id: str,
    ) -> str:
        pair = await self._repo.get_vault_key(user_id=user_id, key_id=key_id)
        if pair is None:
            raise KeyNotFoundError("Key not found")
        _, meta = pair
        new_status = "invalid" if mark_invalid else meta.status
        if mark_invalid:
            updated = await self._repo.update_key_metadata_status(
                user_id=user_id,
                key_id=key_id,
                status="invalid",
            )
            if not updated:
                raise KeyNotFoundError("Key not found")
        await self._repo.append_audit(
            event=event,
            user_id=user_id,
            key_id=key_id,
            actor=actor,
            request_id=request_id,
        )
        return new_status

    async def record_test_outcome(
        self,
        *,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        actor: str,
        request_id: str,
    ) -> str:
        return await self._record_key_event_outcome(
            event="test",
            user_id=user_id,
            key_id=key_id,
            mark_invalid=mark_invalid,
            actor=actor,
            request_id=request_id,
        )

    async def record_use_outcome(
        self,
        *,
        user_id: str,
        key_id: str,
        mark_invalid: bool,
        actor: str,
        request_id: str,
    ) -> str:
        """Record an immutable 'use' audit event and optionally mark metadata status invalid."""
        return await self._record_key_event_outcome(
            event="use",
            user_id=user_id,
            key_id=key_id,
            mark_invalid=mark_invalid,
            actor=actor,
            request_id=request_id,
        )
