"""Virtual API Key & User Routing Preferences persistence (web_role + FORCE RLS + InMemory)."""

from __future__ import annotations

import hmac
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


@dataclass
class VirtualKeyRecord:
    """Hash-only virtual API key record (never stores raw uah_... plaintext)."""

    virtual_key_id: str
    user_id: str
    name: str
    key_prefix: str
    sha256_hash: str
    scopes: tuple[str, ...]
    allowed_agent_modes: tuple[str, ...] | None
    rpm_limit: int
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


@dataclass
class RoutingPreferencesRecord:
    """Per-user routing preferences (Zero-Burn Paid Escalation & Privacy Shield)."""

    user_id: str
    allow_paid_escalation: bool
    privacy_shield: bool
    updated_at: datetime


class VirtualKeysRepository(Protocol):
    """Persistence contract for app.virtual_api_keys and app.user_preferences."""

    async def create_virtual_key(
        self,
        *,
        user_id: str,
        name: str,
        key_prefix: str,
        sha256_hash: str,
        scopes: tuple[str, ...],
        allowed_agent_modes: tuple[str, ...] | None,
        rpm_limit: int,
        expires_at: datetime | None,
    ) -> VirtualKeyRecord: ...

    async def list_virtual_keys(self, user_id: str) -> list[VirtualKeyRecord]: ...

    async def get_virtual_key_by_hash(self, sha256_hash: str) -> VirtualKeyRecord | None: ...

    async def revoke_virtual_key(
        self,
        *,
        user_id: str,
        virtual_key_id: str,
    ) -> VirtualKeyRecord | None: ...

    async def touch_virtual_key_last_used(
        self,
        *,
        user_id: str,
        virtual_key_id: str,
    ) -> None: ...

    async def get_routing_preferences(self, user_id: str) -> RoutingPreferencesRecord: ...

    async def update_routing_preferences(
        self,
        *,
        user_id: str,
        allow_paid_escalation: bool | None = None,
        privacy_shield: bool | None = None,
    ) -> RoutingPreferencesRecord: ...

    async def delete_all_user_virtual_keys(self, user_id: str) -> int: ...


def _parse_str_tuple(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return tuple(str(item) for item in parsed)
        return ()
    if isinstance(raw, (list, tuple)):
        return tuple(str(item) for item in raw)
    return ()


def _parse_optional_str_tuple(raw: Any) -> tuple[str, ...] | None:
    if raw is None:
        return None
    return _parse_str_tuple(raw)


def _row_to_virtual_key(row: Any) -> VirtualKeyRecord:
    return VirtualKeyRecord(
        virtual_key_id=str(row.virtual_key_id),
        user_id=str(row.user_id),
        name=str(row.name),
        key_prefix=str(row.key_prefix),
        sha256_hash=str(row.sha256_hash).strip(),
        scopes=_parse_str_tuple(row.scopes),
        allowed_agent_modes=_parse_optional_str_tuple(row.allowed_agent_modes),
        rpm_limit=int(row.rpm_limit),
        expires_at=row.expires_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        created_at=row.created_at,
    )


class PostgresVirtualKeysRepository:
    """Async PostgreSQL repository running strictly under web_role + FORCE RLS."""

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
    async def _set_rls_virtual_key_hash(conn: Any, sha256_hash: str) -> None:
        await conn.execute(
            text("SELECT set_config('app.current_virtual_key_hash', :vhash, true)"),
            {"vhash": sha256_hash},
        )

    async def create_virtual_key(
        self,
        *,
        user_id: str,
        name: str,
        key_prefix: str,
        sha256_hash: str,
        scopes: tuple[str, ...],
        allowed_agent_modes: tuple[str, ...] | None,
        rpm_limit: int,
        expires_at: datetime | None,
    ) -> VirtualKeyRecord:
        vk_id = str(uuid.uuid4())
        scopes_json = json.dumps(list(scopes))
        modes_json = (
            json.dumps(list(allowed_agent_modes)) if allowed_agent_modes is not None else None
        )
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.virtual_api_keys (
                        virtual_key_id,
                        user_id,
                        name,
                        key_prefix,
                        sha256_hash,
                        scopes,
                        allowed_agent_modes,
                        rpm_limit,
                        expires_at
                    )
                    VALUES (
                        CAST(:vk_id AS uuid),
                        CAST(:uid AS uuid),
                        :name,
                        :key_prefix,
                        :sha256_hash,
                        CAST(:scopes AS jsonb),
                        CAST(:allowed_agent_modes AS jsonb),
                        :rpm_limit,
                        :expires_at
                    )
                    RETURNING
                        virtual_key_id,
                        user_id,
                        name,
                        key_prefix,
                        sha256_hash,
                        scopes,
                        allowed_agent_modes,
                        rpm_limit,
                        expires_at,
                        last_used_at,
                        revoked_at,
                        created_at
                    """
                ),
                {
                    "vk_id": vk_id,
                    "uid": user_id,
                    "name": name,
                    "key_prefix": key_prefix,
                    "sha256_hash": sha256_hash,
                    "scopes": scopes_json,
                    "allowed_agent_modes": modes_json,
                    "rpm_limit": rpm_limit,
                    "expires_at": expires_at,
                },
            )
            row = res.one()
            return _row_to_virtual_key(row)

    async def list_virtual_keys(self, user_id: str) -> list[VirtualKeyRecord]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT
                        virtual_key_id,
                        user_id,
                        name,
                        key_prefix,
                        sha256_hash,
                        scopes,
                        allowed_agent_modes,
                        rpm_limit,
                        expires_at,
                        last_used_at,
                        revoked_at,
                        created_at
                    FROM app.virtual_api_keys
                    WHERE user_id = CAST(:uid AS uuid)
                    ORDER BY created_at DESC
                    """
                ),
                {"uid": user_id},
            )
            return [_row_to_virtual_key(row) for row in res.fetchall()]

    async def get_virtual_key_by_hash(self, sha256_hash: str) -> VirtualKeyRecord | None:
        async with self._engine.begin() as conn:
            await self._set_rls_virtual_key_hash(conn, sha256_hash)
            res = await conn.execute(
                text(
                    """
                    SELECT
                        virtual_key_id,
                        user_id,
                        name,
                        key_prefix,
                        sha256_hash,
                        scopes,
                        allowed_agent_modes,
                        rpm_limit,
                        expires_at,
                        last_used_at,
                        revoked_at,
                        created_at
                    FROM app.virtual_api_keys
                    WHERE sha256_hash = :sha256_hash
                    LIMIT 1
                    """
                ),
                {"sha256_hash": sha256_hash},
            )
            row = res.first()
            if row is None:
                return None
            rec = _row_to_virtual_key(row)
            if not hmac.compare_digest(rec.sha256_hash, sha256_hash):
                return None
            return rec

    async def revoke_virtual_key(
        self,
        *,
        user_id: str,
        virtual_key_id: str,
    ) -> VirtualKeyRecord | None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE app.virtual_api_keys
                    SET revoked_at = COALESCE(revoked_at, now())
                    WHERE user_id = CAST(:uid AS uuid)
                      AND virtual_key_id = CAST(:vk_id AS uuid)
                    RETURNING
                        virtual_key_id,
                        user_id,
                        name,
                        key_prefix,
                        sha256_hash,
                        scopes,
                        allowed_agent_modes,
                        rpm_limit,
                        expires_at,
                        last_used_at,
                        revoked_at,
                        created_at
                    """
                ),
                {"uid": user_id, "vk_id": virtual_key_id},
            )
            row = res.first()
            return _row_to_virtual_key(row) if row is not None else None

    async def touch_virtual_key_last_used(
        self,
        *,
        user_id: str,
        virtual_key_id: str,
    ) -> None:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            await conn.execute(
                text(
                    """
                    UPDATE app.virtual_api_keys
                    SET last_used_at = now()
                    WHERE user_id = CAST(:uid AS uuid)
                      AND virtual_key_id = CAST(:vk_id AS uuid)
                    """
                ),
                {"uid": user_id, "vk_id": virtual_key_id},
            )

    async def get_routing_preferences(self, user_id: str) -> RoutingPreferencesRecord:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT user_id, allow_paid_escalation, privacy_shield, updated_at
                    FROM app.user_preferences
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id},
            )
            row = res.first()
            if row is None:
                return RoutingPreferencesRecord(
                    user_id=user_id,
                    allow_paid_escalation=False,
                    privacy_shield=False,
                    updated_at=datetime.now(UTC),
                )
            return RoutingPreferencesRecord(
                user_id=str(row.user_id),
                allow_paid_escalation=bool(row.allow_paid_escalation),
                privacy_shield=bool(row.privacy_shield),
                updated_at=row.updated_at,
            )

    async def update_routing_preferences(
        self,
        *,
        user_id: str,
        allow_paid_escalation: bool | None = None,
        privacy_shield: bool | None = None,
    ) -> RoutingPreferencesRecord:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            existing = await conn.execute(
                text(
                    """
                    SELECT allow_paid_escalation, privacy_shield
                    FROM app.user_preferences
                    WHERE user_id = CAST(:uid AS uuid)
                    """
                ),
                {"uid": user_id},
            )
            row = existing.first()
            next_paid = (
                allow_paid_escalation
                if allow_paid_escalation is not None
                else (bool(row.allow_paid_escalation) if row is not None else False)
            )
            next_privacy = (
                privacy_shield
                if privacy_shield is not None
                else (bool(row.privacy_shield) if row is not None else False)
            )
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.user_preferences (
                        user_id, allow_paid_escalation, privacy_shield, updated_at
                    )
                    VALUES (CAST(:uid AS uuid), :allow_paid, :privacy_shield, now())
                    ON CONFLICT (user_id) DO UPDATE
                    SET
                        allow_paid_escalation = EXCLUDED.allow_paid_escalation,
                        privacy_shield = EXCLUDED.privacy_shield,
                        updated_at = now()
                    RETURNING user_id, allow_paid_escalation, privacy_shield, updated_at
                    """
                ),
                {
                    "uid": user_id,
                    "allow_paid": next_paid,
                    "privacy_shield": next_privacy,
                },
            )
            saved = res.one()
            return RoutingPreferencesRecord(
                user_id=str(saved.user_id),
                allow_paid_escalation=bool(saved.allow_paid_escalation),
                privacy_shield=bool(saved.privacy_shield),
                updated_at=saved.updated_at,
            )

    async def delete_all_user_virtual_keys(self, user_id: str) -> int:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text("DELETE FROM app.virtual_api_keys WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            await conn.execute(
                text("DELETE FROM app.user_preferences WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            return int(res.rowcount or 0)


class InMemoryVirtualKeysRepository:
    """Deterministic in-memory repository for unit and security tests."""

    def __init__(self) -> None:
        self._keys: dict[str, VirtualKeyRecord] = {}
        self._prefs: dict[str, RoutingPreferencesRecord] = {}

    async def create_virtual_key(
        self,
        *,
        user_id: str,
        name: str,
        key_prefix: str,
        sha256_hash: str,
        scopes: tuple[str, ...],
        allowed_agent_modes: tuple[str, ...] | None,
        rpm_limit: int,
        expires_at: datetime | None,
    ) -> VirtualKeyRecord:
        now = datetime.now(UTC)
        rec = VirtualKeyRecord(
            virtual_key_id=str(uuid.uuid4()),
            user_id=user_id,
            name=name,
            key_prefix=key_prefix,
            sha256_hash=sha256_hash,
            scopes=tuple(scopes),
            allowed_agent_modes=(
                tuple(allowed_agent_modes) if allowed_agent_modes is not None else None
            ),
            rpm_limit=rpm_limit,
            expires_at=expires_at,
            last_used_at=None,
            revoked_at=None,
            created_at=now,
        )
        self._keys[rec.virtual_key_id] = rec
        return rec

    async def list_virtual_keys(self, user_id: str) -> list[VirtualKeyRecord]:
        rows = [k for k in self._keys.values() if k.user_id == user_id]
        rows.sort(key=lambda r: r.created_at, reverse=True)
        return rows

    async def get_virtual_key_by_hash(self, sha256_hash: str) -> VirtualKeyRecord | None:
        for rec in self._keys.values():
            if hmac.compare_digest(rec.sha256_hash, sha256_hash):
                return rec
        return None

    async def revoke_virtual_key(
        self,
        *,
        user_id: str,
        virtual_key_id: str,
    ) -> VirtualKeyRecord | None:
        rec = self._keys.get(virtual_key_id)
        if rec is None or rec.user_id != user_id:
            return None
        if rec.revoked_at is None:
            rec.revoked_at = datetime.now(UTC)
        return rec

    async def touch_virtual_key_last_used(
        self,
        *,
        user_id: str,
        virtual_key_id: str,
    ) -> None:
        rec = self._keys.get(virtual_key_id)
        if rec is not None and rec.user_id == user_id:
            rec.last_used_at = datetime.now(UTC)

    async def get_routing_preferences(self, user_id: str) -> RoutingPreferencesRecord:
        existing = self._prefs.get(user_id)
        if existing is not None:
            return existing
        return RoutingPreferencesRecord(
            user_id=user_id,
            allow_paid_escalation=False,
            privacy_shield=False,
            updated_at=datetime.now(UTC),
        )

    async def update_routing_preferences(
        self,
        *,
        user_id: str,
        allow_paid_escalation: bool | None = None,
        privacy_shield: bool | None = None,
    ) -> RoutingPreferencesRecord:
        prev = await self.get_routing_preferences(user_id)
        updated = RoutingPreferencesRecord(
            user_id=user_id,
            allow_paid_escalation=(
                allow_paid_escalation
                if allow_paid_escalation is not None
                else prev.allow_paid_escalation
            ),
            privacy_shield=(privacy_shield if privacy_shield is not None else prev.privacy_shield),
            updated_at=datetime.now(UTC),
        )
        self._prefs[user_id] = updated
        return updated

    async def delete_all_user_virtual_keys(self, user_id: str) -> int:
        ids = [k for k, v in self._keys.items() if v.user_id == user_id]
        for k in ids:
            self._keys.pop(k, None)
        self._prefs.pop(user_id, None)
        return len(ids)
