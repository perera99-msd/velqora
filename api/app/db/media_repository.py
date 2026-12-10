"""Tenant-isolated media asset & content report persistence (Zone 3, web_role + RLS)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from ..core.redaction import redact_string


def _valid_uuid(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError):
        return None


@dataclass
class MediaAssetRecord:
    asset_id: str
    user_id: str
    thread_id: str | None
    studio_type: str
    direction: str
    object_key: str
    original_filename: str
    mime_type: str
    byte_size: int
    sha256_hex: str
    scan_status: str
    provider_id: str | None
    model_id: str | None
    prompt_summary: str | None
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def to_public_dict(self) -> dict[str, Any]:
        """Public summary DTO (never exposes internal object_key storage path)."""
        return {
            "asset_id": self.asset_id,
            "thread_id": self.thread_id,
            "studio_type": self.studio_type,
            "direction": self.direction,
            "original_filename": self.original_filename,
            "mime_type": self.mime_type,
            "byte_size": self.byte_size,
            "sha256_hex": self.sha256_hex,
            "scan_status": self.scan_status,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "prompt_summary": self.prompt_summary,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class ContentReportRecord:
    report_id: str
    user_id: str
    asset_id: str
    reason: str
    notes: str | None
    status: str
    created_at: datetime
    resolved_at: datetime | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_id": self.report_id,
            "asset_id": self.asset_id,
            "reason": self.reason,
            "notes": self.notes,
            "status": self.status,
            "taken_down": self.status == "taken_down",
            "created_at": self.created_at.isoformat(),
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
        }


class MediaRepository(Protocol):
    """Persistence contract for media_assets and content_reports."""

    async def create_asset(
        self,
        *,
        asset_id: str,
        user_id: str,
        studio_type: str,
        direction: str,
        object_key: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        sha256_hex: str,
        scan_status: str = "pending_scan",
        thread_id: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        prompt_summary: str | None = None,
        expires_at: datetime | None = None,
    ) -> MediaAssetRecord: ...

    async def get_asset(self, *, user_id: str, asset_id: str) -> MediaAssetRecord | None: ...

    async def update_asset_scan(
        self,
        *,
        user_id: str,
        asset_id: str,
        scan_status: str,
        object_key: str | None = None,
    ) -> MediaAssetRecord | None: ...

    async def list_expired_assets(
        self,
        *,
        user_id: str,
        as_of: datetime | None = None,
    ) -> list[MediaAssetRecord]: ...

    async def list_all_expired_assets(
        self,
        *,
        as_of: datetime | None = None,
    ) -> list[MediaAssetRecord]: ...

    async def list_assets(
        self,
        *,
        user_id: str,
        studio_type: str | None = None,
        direction: str | None = None,
        limit: int = 24,
        offset: int = 0,
    ) -> tuple[list[MediaAssetRecord], int]: ...

    async def create_report(
        self,
        *,
        user_id: str,
        asset_id: str,
        reason: str,
        notes: str | None = None,
        taken_down: bool = False,
    ) -> ContentReportRecord | None: ...

    async def delete_all_user_assets(self, *, user_id: str) -> list[str]: ...


class PostgresMediaRepository:
    """Async PostgreSQL repository enforcing explicit user_id predicates + FORCE RLS."""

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
    def _row_to_asset(row: Any) -> MediaAssetRecord:
        return MediaAssetRecord(
            asset_id=str(row.asset_id),
            user_id=str(row.user_id),
            thread_id=str(row.thread_id) if row.thread_id is not None else None,
            studio_type=str(row.studio_type),
            direction=str(row.direction),
            object_key=str(row.object_key),
            original_filename=str(row.original_filename),
            mime_type=str(row.mime_type),
            byte_size=int(row.byte_size),
            sha256_hex=str(row.sha256_hex),
            scan_status=str(row.scan_status),
            provider_id=str(row.provider_id) if row.provider_id is not None else None,
            model_id=str(row.model_id) if row.model_id is not None else None,
            prompt_summary=str(row.prompt_summary) if row.prompt_summary is not None else None,
            expires_at=row.expires_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _row_to_report(row: Any) -> ContentReportRecord:
        return ContentReportRecord(
            report_id=str(row.report_id),
            user_id=str(row.user_id),
            asset_id=str(row.asset_id),
            reason=str(row.reason),
            notes=str(row.notes) if row.notes is not None else None,
            status=str(row.status),
            created_at=row.created_at,
            resolved_at=row.resolved_at,
        )

    async def create_asset(
        self,
        *,
        asset_id: str,
        user_id: str,
        studio_type: str,
        direction: str,
        object_key: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        sha256_hex: str,
        scan_status: str = "pending_scan",
        thread_id: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        prompt_summary: str | None = None,
        expires_at: datetime | None = None,
    ) -> MediaAssetRecord:
        valid_tid = _valid_uuid(thread_id)
        safe_prompt = redact_string(prompt_summary) if prompt_summary else None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.media_assets (
                        asset_id, user_id, thread_id, studio_type, direction,
                        object_key, original_filename, mime_type, byte_size,
                        sha256_hex, scan_status, provider_id, model_id,
                        prompt_summary, expires_at
                    )
                    VALUES (
                        CAST(:aid AS uuid), CAST(:uid AS uuid), CAST(:tid AS uuid),
                        :studio_type, :direction, :object_key, :original_filename,
                        :mime_type, :byte_size, :sha256_hex, :scan_status,
                        :provider_id, :model_id, :prompt_summary, :expires_at
                    )
                    RETURNING asset_id, user_id, thread_id, studio_type, direction,
                              object_key, original_filename, mime_type, byte_size,
                              sha256_hex, scan_status, provider_id, model_id,
                              prompt_summary, expires_at, created_at, updated_at
                    """
                ),
                {
                    "aid": asset_id,
                    "uid": user_id,
                    "tid": valid_tid,
                    "studio_type": studio_type,
                    "direction": direction,
                    "object_key": object_key,
                    "original_filename": original_filename,
                    "mime_type": mime_type,
                    "byte_size": byte_size,
                    "sha256_hex": sha256_hex,
                    "scan_status": scan_status,
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "prompt_summary": safe_prompt,
                    "expires_at": expires_at,
                },
            )
            return self._row_to_asset(res.fetchone())

    async def get_asset(self, *, user_id: str, asset_id: str) -> MediaAssetRecord | None:
        aid = _valid_uuid(asset_id)
        if aid is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT asset_id, user_id, thread_id, studio_type, direction,
                           object_key, original_filename, mime_type, byte_size,
                           sha256_hex, scan_status, provider_id, model_id,
                           prompt_summary, expires_at, created_at, updated_at
                    FROM app.media_assets
                    WHERE user_id = CAST(:uid AS uuid) AND asset_id = CAST(:aid AS uuid)
                    """
                ),
                {"uid": user_id, "aid": aid},
            )
            row = res.fetchone()
            return self._row_to_asset(row) if row is not None else None

    async def update_asset_scan(
        self,
        *,
        user_id: str,
        asset_id: str,
        scan_status: str,
        object_key: str | None = None,
    ) -> MediaAssetRecord | None:
        aid = _valid_uuid(asset_id)
        if aid is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE app.media_assets
                    SET scan_status = :scan_status,
                        object_key = COALESCE(:object_key, object_key),
                        updated_at = now()
                    WHERE user_id = CAST(:uid AS uuid) AND asset_id = CAST(:aid AS uuid)
                    RETURNING asset_id, user_id, thread_id, studio_type, direction,
                              object_key, original_filename, mime_type, byte_size,
                              sha256_hex, scan_status, provider_id, model_id,
                              prompt_summary, expires_at, created_at, updated_at
                    """
                ),
                {
                    "uid": user_id,
                    "aid": aid,
                    "scan_status": scan_status,
                    "object_key": object_key,
                },
            )
            row = res.fetchone()
            return self._row_to_asset(row) if row is not None else None

    async def list_expired_assets(
        self,
        *,
        user_id: str,
        as_of: datetime | None = None,
    ) -> list[MediaAssetRecord]:
        cutoff = as_of or datetime.now(UTC)
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT asset_id, user_id, thread_id, studio_type, direction,
                           object_key, original_filename, mime_type, byte_size,
                           sha256_hex, scan_status, provider_id, model_id,
                           prompt_summary, expires_at, created_at, updated_at
                    FROM app.media_assets
                    WHERE user_id = CAST(:uid AS uuid)
                      AND expires_at IS NOT NULL
                      AND expires_at <= :cutoff
                      AND scan_status <> 'deleted'
                    """
                ),
                {"uid": user_id, "cutoff": cutoff},
            )
            return [self._row_to_asset(r) for r in res.fetchall()]

    async def list_all_expired_assets(
        self,
        *,
        as_of: datetime | None = None,
    ) -> list[MediaAssetRecord]:
        cutoff = as_of or datetime.now(UTC)
        expired: list[MediaAssetRecord] = []
        async with self._engine.begin() as conn:
            users_res = await conn.execute(text("SELECT user_id FROM app.users"))
            user_ids = [str(r.user_id) for r in users_res.fetchall()]
            for uid in user_ids:
                await self._set_rls_user(conn, uid)
                res = await conn.execute(
                    text(
                        """
                        SELECT asset_id, user_id, thread_id, studio_type, direction,
                               object_key, original_filename, mime_type, byte_size,
                               sha256_hex, scan_status, provider_id, model_id,
                               prompt_summary, expires_at, created_at, updated_at
                        FROM app.media_assets
                        WHERE user_id = CAST(:uid AS uuid)
                          AND expires_at IS NOT NULL
                          AND expires_at <= :cutoff
                          AND scan_status <> 'deleted'
                        """
                    ),
                    {"uid": uid, "cutoff": cutoff},
                )
                expired.extend(self._row_to_asset(r) for r in res.fetchall())
        return expired

    async def list_assets(
        self,
        *,
        user_id: str,
        studio_type: str | None = None,
        direction: str | None = None,
        limit: int = 24,
        offset: int = 0,
    ) -> tuple[list[MediaAssetRecord], int]:
        clamped_limit = max(1, min(limit, 100))
        clamped_offset = max(0, offset)
        params: dict[str, Any] = {
            "uid": user_id,
            "studio_type": studio_type,
            "direction": direction,
            "lim": clamped_limit,
            "off": clamped_offset,
        }
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            cnt = await conn.execute(
                text(
                    """
                    SELECT COUNT(*) AS total
                    FROM app.media_assets
                    WHERE user_id = CAST(:uid AS uuid)
                      AND scan_status = 'clean'
                      AND (CAST(:studio_type AS text) IS NULL OR studio_type = :studio_type)
                      AND (CAST(:direction AS text) IS NULL OR direction = :direction)
                    """
                ),
                params,
            )
            count_row = cnt.fetchone()
            total = int(count_row.total) if count_row is not None else 0
            res = await conn.execute(
                text(
                    """
                    SELECT asset_id, user_id, thread_id, studio_type, direction,
                           object_key, original_filename, mime_type, byte_size,
                           sha256_hex, scan_status, provider_id, model_id,
                           prompt_summary, expires_at, created_at, updated_at
                    FROM app.media_assets
                    WHERE user_id = CAST(:uid AS uuid)
                      AND scan_status = 'clean'
                      AND (CAST(:studio_type AS text) IS NULL OR studio_type = :studio_type)
                      AND (CAST(:direction AS text) IS NULL OR direction = :direction)
                    ORDER BY created_at DESC, asset_id DESC
                    LIMIT :lim OFFSET :off
                    """
                ),
                params,
            )
            return [self._row_to_asset(r) for r in res.fetchall()], total

    async def create_report(
        self,
        *,
        user_id: str,
        asset_id: str,
        reason: str,
        notes: str | None = None,
        taken_down: bool = False,
    ) -> ContentReportRecord | None:
        aid = _valid_uuid(asset_id)
        if aid is None:
            return None
        rid = str(uuid.uuid4())
        status_val = "taken_down" if taken_down else "open"
        safe_notes = redact_string(notes.strip()) if notes and notes.strip() else None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            chk = await conn.execute(
                text(
                    """
                    SELECT asset_id FROM app.media_assets
                    WHERE user_id = CAST(:uid AS uuid) AND asset_id = CAST(:aid AS uuid)
                    """
                ),
                {"uid": user_id, "aid": aid},
            )
            if chk.fetchone() is None:
                return None
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.content_reports (
                        report_id, user_id, asset_id, reason, notes, status, resolved_at
                    )
                    VALUES (
                        CAST(:rid AS uuid), CAST(:uid AS uuid), CAST(:aid AS uuid),
                        :reason, :notes, :status,
                        CASE WHEN :taken_down THEN now() ELSE NULL END
                    )
                    RETURNING report_id, user_id, asset_id, reason, notes, status,
                              created_at, resolved_at
                    """
                ),
                {
                    "rid": rid,
                    "uid": user_id,
                    "aid": aid,
                    "reason": reason,
                    "notes": safe_notes,
                    "status": status_val,
                    "taken_down": taken_down,
                },
            )
            return self._row_to_report(res.fetchone())

    async def delete_all_user_assets(self, *, user_id: str) -> list[str]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    "DELETE FROM app.media_assets "
                    "WHERE user_id = CAST(:uid AS uuid) "
                    "RETURNING object_key"
                ),
                {"uid": user_id},
            )
            return [str(r.object_key) for r in res.fetchall() if r.object_key]


class InMemoryMediaRepository:
    """Tenant-isolated in-memory media repository for deterministic unit/API tests."""

    def __init__(self) -> None:
        self._assets: dict[str, MediaAssetRecord] = {}
        self._reports: dict[str, ContentReportRecord] = {}

    async def create_asset(
        self,
        *,
        asset_id: str,
        user_id: str,
        studio_type: str,
        direction: str,
        object_key: str,
        original_filename: str,
        mime_type: str,
        byte_size: int,
        sha256_hex: str,
        scan_status: str = "pending_scan",
        thread_id: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        prompt_summary: str | None = None,
        expires_at: datetime | None = None,
    ) -> MediaAssetRecord:
        now = datetime.now(UTC)
        rec = MediaAssetRecord(
            asset_id=asset_id,
            user_id=user_id,
            thread_id=_valid_uuid(thread_id),
            studio_type=studio_type,
            direction=direction,
            object_key=object_key,
            original_filename=original_filename,
            mime_type=mime_type,
            byte_size=byte_size,
            sha256_hex=sha256_hex,
            scan_status=scan_status,
            provider_id=provider_id,
            model_id=model_id,
            prompt_summary=redact_string(prompt_summary) if prompt_summary else None,
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        self._assets[rec.asset_id] = rec
        return rec

    async def get_asset(self, *, user_id: str, asset_id: str) -> MediaAssetRecord | None:
        rec = self._assets.get(asset_id)
        if rec is None or rec.user_id != user_id:
            return None
        return rec

    async def update_asset_scan(
        self,
        *,
        user_id: str,
        asset_id: str,
        scan_status: str,
        object_key: str | None = None,
    ) -> MediaAssetRecord | None:
        rec = self._assets.get(asset_id)
        if rec is None or rec.user_id != user_id:
            return None
        rec.scan_status = scan_status
        if object_key is not None:
            rec.object_key = object_key
        rec.updated_at = datetime.now(UTC)
        return rec

    async def list_expired_assets(
        self,
        *,
        user_id: str,
        as_of: datetime | None = None,
    ) -> list[MediaAssetRecord]:
        cutoff = as_of or datetime.now(UTC)
        return [
            a
            for a in self._assets.values()
            if a.user_id == user_id
            and a.expires_at is not None
            and a.expires_at <= cutoff
            and a.scan_status != "deleted"
        ]

    async def list_all_expired_assets(
        self,
        *,
        as_of: datetime | None = None,
    ) -> list[MediaAssetRecord]:
        cutoff = as_of or datetime.now(UTC)
        return [
            a
            for a in self._assets.values()
            if a.expires_at is not None and a.expires_at <= cutoff and a.scan_status != "deleted"
        ]

    async def list_assets(
        self,
        *,
        user_id: str,
        studio_type: str | None = None,
        direction: str | None = None,
        limit: int = 24,
        offset: int = 0,
    ) -> tuple[list[MediaAssetRecord], int]:
        clamped_limit = max(1, min(limit, 100))
        clamped_offset = max(0, offset)
        filtered = [
            a
            for a in self._assets.values()
            if a.user_id == user_id
            and a.scan_status == "clean"
            and (studio_type is None or a.studio_type == studio_type)
            and (direction is None or a.direction == direction)
        ]
        filtered.sort(key=lambda r: (r.created_at, r.asset_id), reverse=True)
        total = len(filtered)
        return filtered[clamped_offset : clamped_offset + clamped_limit], total

    async def create_report(
        self,
        *,
        user_id: str,
        asset_id: str,
        reason: str,
        notes: str | None = None,
        taken_down: bool = False,
    ) -> ContentReportRecord | None:
        asset = self._assets.get(asset_id)
        if asset is None or asset.user_id != user_id:
            return None
        now = datetime.now(UTC)
        rec = ContentReportRecord(
            report_id=str(uuid.uuid4()),
            user_id=user_id,
            asset_id=asset_id,
            reason=reason,
            notes=redact_string(notes.strip()) if notes and notes.strip() else None,
            status="taken_down" if taken_down else "open",
            created_at=now,
            resolved_at=now if taken_down else None,
        )
        self._reports[rec.report_id] = rec
        return rec

    async def delete_all_user_assets(self, *, user_id: str) -> list[str]:
        a_ids = [k for k, v in self._assets.items() if v.user_id == user_id]
        obj_keys: list[str] = []
        for k in a_ids:
            asset = self._assets.pop(k, None)
            if asset is not None and asset.object_key:
                obj_keys.append(asset.object_key)
        r_ids = [k for k, v in self._reports.items() if v.user_id == user_id]
        for k in r_ids:
            self._reports.pop(k, None)
        return obj_keys
