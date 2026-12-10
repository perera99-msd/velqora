"""Tenant-isolated chat folder, thread & branched message persistence (Zone 3)."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from ..core.redaction import redact_string

_FORBIDDEN_METADATA_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "plaintext",
        "authorization",
        "bearer",
        "password",
        "secret",
        "access_token",
        "refresh_token",
    }
)


def _valid_uuid(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError):
        return None


def sanitize_metadata(payload: dict[str, Any] | None) -> dict[str, Any]:
    """Recursively strip sensitive keys and redact any secret patterns before persistence."""
    if not payload or not isinstance(payload, dict):
        return {}

    def _clean(obj: Any) -> Any:
        if isinstance(obj, str):
            return redact_string(obj)
        if isinstance(obj, dict):
            cleaned: dict[str, Any] = {}
            for k, v in obj.items():
                key_str = str(k)
                if key_str.strip().lower() in _FORBIDDEN_METADATA_KEYS:
                    continue
                cleaned[key_str] = _clean(v)
            return cleaned
        if isinstance(obj, list):
            return [_clean(item) for item in obj]
        return obj

    result = _clean(payload)
    return result if isinstance(result, dict) else {}


@dataclass
class ChatFolderRecord:
    folder_id: str
    user_id: str
    name: str
    sort_order: int
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "folder_id": self.folder_id,
            "name": self.name,
            "sort_order": self.sort_order,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class ChatThreadRecord:
    thread_id: str
    user_id: str
    folder_id: str | None
    title: str
    agent_mode: str
    pinned: bool
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "folder_id": self.folder_id,
            "title": self.title,
            "agent_mode": self.agent_mode,
            "pinned": self.pinned,
            "archived_at": self.archived_at.isoformat() if self.archived_at else None,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass
class ChatMessageRecord:
    message_id: str
    thread_id: str
    user_id: str
    parent_message_id: str | None
    role: str
    content: str
    status: str
    provider_id: str | None
    model_id: str | None
    provider_error_code: str | None
    metadata_json: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "thread_id": self.thread_id,
            "parent_message_id": self.parent_message_id,
            "role": self.role,
            "content": self.content,
            "status": self.status,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "provider_error_code": self.provider_error_code,
            "metadata_json": dict(self.metadata_json),
            "created_at": self.created_at.isoformat(),
        }


def build_branch_groups(messages: list[ChatMessageRecord]) -> dict[str, list[str]]:
    """Group sibling message IDs by parent_message_id (or 'root') in creation order."""
    groups: dict[str, list[str]] = {}
    for msg in messages:
        key = msg.parent_message_id if msg.parent_message_id is not None else "root"
        groups.setdefault(key, []).append(msg.message_id)
    return groups


class ChatRepository(Protocol):
    """Persistence contract for chat folders, threads, and branched messages."""

    async def list_folders(self, user_id: str) -> list[ChatFolderRecord]: ...

    async def get_folder(self, user_id: str, folder_id: str) -> ChatFolderRecord | None: ...

    async def create_folder(
        self,
        *,
        user_id: str,
        name: str,
        sort_order: int = 0,
    ) -> ChatFolderRecord: ...

    async def update_folder(
        self,
        *,
        user_id: str,
        folder_id: str,
        name: str | None = None,
        sort_order: int | None = None,
    ) -> ChatFolderRecord | None: ...

    async def delete_folder(self, *, user_id: str, folder_id: str) -> bool: ...

    async def list_threads(
        self,
        *,
        user_id: str,
        folder_id: str | None = None,
        q: str | None = None,
        include_archived: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ChatThreadRecord], int]: ...

    async def get_thread(self, *, user_id: str, thread_id: str) -> ChatThreadRecord | None: ...

    async def create_thread(
        self,
        *,
        user_id: str,
        title: str = "New Chat",
        agent_mode: str = "general",
        folder_id: str | None = None,
    ) -> ChatThreadRecord | None: ...

    async def update_thread(
        self,
        *,
        user_id: str,
        thread_id: str,
        title: str | None = None,
        folder_id_set: bool = False,
        folder_id: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> ChatThreadRecord | None: ...

    async def delete_thread(self, *, user_id: str, thread_id: str) -> bool: ...

    async def list_messages(self, *, user_id: str, thread_id: str) -> list[ChatMessageRecord]: ...

    async def get_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        message_id: str,
    ) -> ChatMessageRecord | None: ...

    async def create_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        parent_message_id: str | None = None,
        status: str = "completed",
        provider_id: str | None = None,
        model_id: str | None = None,
        provider_error_code: str | None = None,
        clear_provider_error_code: bool = False,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None: ...

    async def update_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        message_id: str,
        content: str | None = None,
        status: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        provider_error_code: str | None = None,
        clear_provider_error_code: bool = False,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None: ...

    async def create_branch_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        target_message_id: str,
        content: str,
        role: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None: ...

    async def delete_all_user_data(self, *, user_id: str) -> int: ...


class PostgresChatRepository:
    """Async PostgreSQL chat repository running under web_role + explicit user_id + RLS."""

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
    def _row_to_folder(row: Any) -> ChatFolderRecord:
        return ChatFolderRecord(
            folder_id=str(row.folder_id),
            user_id=str(row.user_id),
            name=str(row.name),
            sort_order=int(row.sort_order),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _row_to_thread(row: Any) -> ChatThreadRecord:
        return ChatThreadRecord(
            thread_id=str(row.thread_id),
            user_id=str(row.user_id),
            folder_id=str(row.folder_id) if row.folder_id is not None else None,
            title=str(row.title),
            agent_mode=str(row.agent_mode),
            pinned=bool(row.pinned),
            archived_at=row.archived_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    @staticmethod
    def _row_to_message(row: Any) -> ChatMessageRecord:
        raw_meta = row.metadata_json
        if isinstance(raw_meta, str):
            try:
                parsed_meta = json.loads(raw_meta)
            except ValueError:
                parsed_meta = {}
        elif isinstance(raw_meta, dict):
            parsed_meta = dict(raw_meta)
        else:
            parsed_meta = {}
        return ChatMessageRecord(
            message_id=str(row.message_id),
            thread_id=str(row.thread_id),
            user_id=str(row.user_id),
            parent_message_id=(
                str(row.parent_message_id) if row.parent_message_id is not None else None
            ),
            role=str(row.role),
            content=str(row.content),
            status=str(row.status),
            provider_id=str(row.provider_id) if row.provider_id is not None else None,
            model_id=str(row.model_id) if row.model_id is not None else None,
            provider_error_code=(
                str(row.provider_error_code) if row.provider_error_code is not None else None
            ),
            metadata_json=parsed_meta,
            created_at=row.created_at,
        )

    async def list_folders(self, user_id: str) -> list[ChatFolderRecord]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT folder_id, user_id, name, sort_order, created_at, updated_at
                    FROM app.chat_folders
                    WHERE user_id = CAST(:uid AS uuid)
                    ORDER BY sort_order ASC, created_at ASC
                    """
                ),
                {"uid": user_id},
            )
            return [self._row_to_folder(r) for r in res.fetchall()]

    async def get_folder(self, user_id: str, folder_id: str) -> ChatFolderRecord | None:
        fid = _valid_uuid(folder_id)
        if fid is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT folder_id, user_id, name, sort_order, created_at, updated_at
                    FROM app.chat_folders
                    WHERE user_id = CAST(:uid AS uuid) AND folder_id = CAST(:fid AS uuid)
                    """
                ),
                {"uid": user_id, "fid": fid},
            )
            row = res.fetchone()
            return self._row_to_folder(row) if row is not None else None

    async def create_folder(
        self,
        *,
        user_id: str,
        name: str,
        sort_order: int = 0,
    ) -> ChatFolderRecord:
        fid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.chat_folders (folder_id, user_id, name, sort_order)
                    VALUES (CAST(:fid AS uuid), CAST(:uid AS uuid), :name, :sort_order)
                    RETURNING folder_id, user_id, name, sort_order, created_at, updated_at
                    """
                ),
                {"fid": fid, "uid": user_id, "name": name.strip(), "sort_order": sort_order},
            )
            return self._row_to_folder(res.fetchone())

    async def update_folder(
        self,
        *,
        user_id: str,
        folder_id: str,
        name: str | None = None,
        sort_order: int | None = None,
    ) -> ChatFolderRecord | None:
        fid = _valid_uuid(folder_id)
        if fid is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE app.chat_folders
                    SET name = COALESCE(:name, name),
                        sort_order = COALESCE(:sort_order, sort_order),
                        updated_at = now()
                    WHERE user_id = CAST(:uid AS uuid) AND folder_id = CAST(:fid AS uuid)
                    RETURNING folder_id, user_id, name, sort_order, created_at, updated_at
                    """
                ),
                {
                    "uid": user_id,
                    "fid": fid,
                    "name": name.strip() if name is not None else None,
                    "sort_order": sort_order,
                },
            )
            row = res.fetchone()
            return self._row_to_folder(row) if row is not None else None

    async def delete_folder(self, *, user_id: str, folder_id: str) -> bool:
        fid = _valid_uuid(folder_id)
        if fid is None:
            return False
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    DELETE FROM app.chat_folders
                    WHERE user_id = CAST(:uid AS uuid) AND folder_id = CAST(:fid AS uuid)
                    RETURNING folder_id
                    """
                ),
                {"uid": user_id, "fid": fid},
            )
            return res.fetchone() is not None

    async def list_threads(
        self,
        *,
        user_id: str,
        folder_id: str | None = None,
        q: str | None = None,
        include_archived: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ChatThreadRecord], int]:
        fid: str | None = None
        if folder_id is not None:
            fid = _valid_uuid(folder_id)
            if fid is None:
                return [], 0
        cleaned_q = q.strip() if q and q.strip() else ""
        escaped = cleaned_q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        params: dict[str, Any] = {
            "uid": user_id,
            "include_archived": include_archived,
            "fid": fid,
            "has_q": bool(cleaned_q),
            "q": cleaned_q,
            "like_q": f"%{escaped}%" if cleaned_q else "",
            "limit": max(1, min(limit, 100)),
            "offset": max(0, offset),
        }

        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            count_res = await conn.execute(
                text(
                    """
                    SELECT COUNT(*)
                    FROM app.chat_threads t
                    WHERE t.user_id = CAST(:uid AS uuid)
                      AND (:include_archived OR t.archived_at IS NULL)
                      AND (CAST(:fid AS uuid) IS NULL OR t.folder_id = CAST(:fid AS uuid))
                      AND (
                          NOT :has_q
                          OR to_tsvector('english', t.title) @@ plainto_tsquery('english', :q)
                          OR t.title ILIKE :like_q ESCAPE '\\'
                          OR EXISTS (
                              SELECT 1 FROM app.chat_messages m
                              WHERE m.thread_id = t.thread_id
                                AND m.user_id = CAST(:uid AS uuid)
                                AND (
                                    to_tsvector('english', m.content)
                                        @@ plainto_tsquery('english', :q)
                                    OR m.content ILIKE :like_q ESCAPE '\\'
                                )
                          )
                      )
                    """
                ),
                params,
            )
            total = int(count_res.scalar() or 0)
            res = await conn.execute(
                text(
                    """
                    SELECT t.thread_id, t.user_id, t.folder_id, t.title, t.agent_mode,
                           t.pinned, t.archived_at, t.created_at, t.updated_at
                    FROM app.chat_threads t
                    WHERE t.user_id = CAST(:uid AS uuid)
                      AND (:include_archived OR t.archived_at IS NULL)
                      AND (CAST(:fid AS uuid) IS NULL OR t.folder_id = CAST(:fid AS uuid))
                      AND (
                          NOT :has_q
                          OR to_tsvector('english', t.title) @@ plainto_tsquery('english', :q)
                          OR t.title ILIKE :like_q ESCAPE '\\'
                          OR EXISTS (
                              SELECT 1 FROM app.chat_messages m
                              WHERE m.thread_id = t.thread_id
                                AND m.user_id = CAST(:uid AS uuid)
                                AND (
                                    to_tsvector('english', m.content)
                                        @@ plainto_tsquery('english', :q)
                                    OR m.content ILIKE :like_q ESCAPE '\\'
                                )
                          )
                      )
                    ORDER BY t.pinned DESC, t.updated_at DESC
                    LIMIT :limit OFFSET :offset
                    """
                ),
                params,
            )
            return [self._row_to_thread(r) for r in res.fetchall()], total

    async def get_thread(self, *, user_id: str, thread_id: str) -> ChatThreadRecord | None:
        tid = _valid_uuid(thread_id)
        if tid is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT thread_id, user_id, folder_id, title, agent_mode,
                           pinned, archived_at, created_at, updated_at
                    FROM app.chat_threads
                    WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                    """
                ),
                {"uid": user_id, "tid": tid},
            )
            row = res.fetchone()
            return self._row_to_thread(row) if row is not None else None

    async def create_thread(
        self,
        *,
        user_id: str,
        title: str = "New Chat",
        agent_mode: str = "general",
        folder_id: str | None = None,
    ) -> ChatThreadRecord | None:
        fid: str | None = None
        if folder_id is not None:
            fid = _valid_uuid(folder_id)
            if fid is None:
                return None

        tid = str(uuid.uuid4())
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            if fid is not None:
                fchk = await conn.execute(
                    text(
                        """
                        SELECT folder_id FROM app.chat_folders
                        WHERE user_id = CAST(:uid AS uuid) AND folder_id = CAST(:fid AS uuid)
                        """
                    ),
                    {"uid": user_id, "fid": fid},
                )
                if fchk.fetchone() is None:
                    return None
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.chat_threads (thread_id, user_id, folder_id, title, agent_mode)
                    VALUES (
                        CAST(:tid AS uuid),
                        CAST(:uid AS uuid),
                        CAST(:fid AS uuid),
                        :title,
                        :agent_mode
                    )
                    RETURNING thread_id, user_id, folder_id, title, agent_mode,
                              pinned, archived_at, created_at, updated_at
                    """
                ),
                {
                    "tid": tid,
                    "uid": user_id,
                    "fid": fid,
                    "title": title.strip() or "New Chat",
                    "agent_mode": agent_mode.strip() or "general",
                },
            )
            return self._row_to_thread(res.fetchone())

    async def update_thread(
        self,
        *,
        user_id: str,
        thread_id: str,
        title: str | None = None,
        folder_id_set: bool = False,
        folder_id: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> ChatThreadRecord | None:
        tid = _valid_uuid(thread_id)
        if tid is None:
            return None
        resolved_fid: str | None = None
        if folder_id_set and folder_id is not None:
            resolved_fid = _valid_uuid(folder_id)
            if resolved_fid is None:
                return None

        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            if folder_id_set and resolved_fid is not None:
                fchk = await conn.execute(
                    text(
                        """
                        SELECT folder_id FROM app.chat_folders
                        WHERE user_id = CAST(:uid AS uuid) AND folder_id = CAST(:fid AS uuid)
                        """
                    ),
                    {"uid": user_id, "fid": resolved_fid},
                )
                if fchk.fetchone() is None:
                    return None

            params: dict[str, Any] = {
                "uid": user_id,
                "tid": tid,
                "title": title.strip() if title is not None else None,
                "folder_id_set": folder_id_set,
                "fid": resolved_fid,
                "pinned": pinned,
                "archived_set": archived is not None,
                "archived": bool(archived) if archived is not None else False,
            }

            res = await conn.execute(
                text(
                    """
                    UPDATE app.chat_threads
                    SET title = COALESCE(:title, title),
                        folder_id = CASE
                            WHEN :folder_id_set THEN CAST(:fid AS uuid)
                            ELSE folder_id
                        END,
                        pinned = COALESCE(:pinned, pinned),
                        archived_at = CASE
                            WHEN :archived_set AND :archived THEN now()
                            WHEN :archived_set AND NOT :archived THEN NULL
                            ELSE archived_at
                        END,
                        updated_at = now()
                    WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                    RETURNING thread_id, user_id, folder_id, title, agent_mode,
                              pinned, archived_at, created_at, updated_at
                    """
                ),
                params,
            )
            row = res.fetchone()
            return self._row_to_thread(row) if row is not None else None

    async def delete_thread(self, *, user_id: str, thread_id: str) -> bool:
        tid = _valid_uuid(thread_id)
        if tid is None:
            return False
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    DELETE FROM app.chat_threads
                    WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                    RETURNING thread_id
                    """
                ),
                {"uid": user_id, "tid": tid},
            )
            return res.fetchone() is not None

    async def list_messages(self, *, user_id: str, thread_id: str) -> list[ChatMessageRecord]:
        tid = _valid_uuid(thread_id)
        if tid is None:
            return []
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT message_id, thread_id, user_id, parent_message_id, role, content,
                           status, provider_id, model_id, provider_error_code,
                           metadata_json, created_at
                    FROM app.chat_messages
                    WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                    ORDER BY created_at ASC, message_id ASC
                    """
                ),
                {"uid": user_id, "tid": tid},
            )
            return [self._row_to_message(r) for r in res.fetchall()]

    async def get_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        message_id: str,
    ) -> ChatMessageRecord | None:
        tid = _valid_uuid(thread_id)
        mid = _valid_uuid(message_id)
        if tid is None or mid is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT message_id, thread_id, user_id, parent_message_id, role, content,
                           status, provider_id, model_id, provider_error_code,
                           metadata_json, created_at
                    FROM app.chat_messages
                    WHERE user_id = CAST(:uid AS uuid)
                      AND thread_id = CAST(:tid AS uuid)
                      AND message_id = CAST(:mid AS uuid)
                    """
                ),
                {"uid": user_id, "tid": tid, "mid": mid},
            )
            row = res.fetchone()
            return self._row_to_message(row) if row is not None else None

    async def create_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        parent_message_id: str | None = None,
        status: str = "completed",
        provider_id: str | None = None,
        model_id: str | None = None,
        provider_error_code: str | None = None,
        clear_provider_error_code: bool = False,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None:
        tid = _valid_uuid(thread_id)
        if tid is None:
            return None
        pid: str | None = None
        if parent_message_id is not None:
            pid = _valid_uuid(parent_message_id)
            if pid is None:
                return None

        mid = str(uuid.uuid4())
        safe_meta = sanitize_metadata(metadata_json)
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            tchk = await conn.execute(
                text(
                    """
                    SELECT thread_id FROM app.chat_threads
                    WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                    """
                ),
                {"uid": user_id, "tid": tid},
            )
            if tchk.fetchone() is None:
                return None
            if pid is not None:
                pchk = await conn.execute(
                    text(
                        """
                        SELECT message_id FROM app.chat_messages
                        WHERE user_id = CAST(:uid AS uuid)
                          AND thread_id = CAST(:tid AS uuid)
                          AND message_id = CAST(:pid AS uuid)
                        """
                    ),
                    {"uid": user_id, "tid": tid, "pid": pid},
                )
                if pchk.fetchone() is None:
                    return None
            res = await conn.execute(
                text(
                    """
                    INSERT INTO app.chat_messages (
                        message_id, thread_id, user_id, parent_message_id, role, content,
                        status, provider_id, model_id, provider_error_code, metadata_json
                    )
                    VALUES (
                        CAST(:mid AS uuid),
                        CAST(:tid AS uuid),
                        CAST(:uid AS uuid),
                        CAST(:pid AS uuid),
                        :role,
                        :content,
                        :status,
                        :provider_id,
                        :model_id,
                        :provider_error_code,
                        CAST(:metadata_json AS jsonb)
                    )
                    RETURNING message_id, thread_id, user_id, parent_message_id, role, content,
                              status, provider_id, model_id, provider_error_code,
                              metadata_json, created_at
                    """
                ),
                {
                    "mid": mid,
                    "tid": tid,
                    "uid": user_id,
                    "pid": pid,
                    "role": role,
                    "content": content,
                    "status": status,
                    "provider_id": provider_id,
                    "model_id": model_id,
                    "provider_error_code": provider_error_code,
                    "metadata_json": json.dumps(safe_meta),
                },
            )
            await conn.execute(
                text(
                    """
                    UPDATE app.chat_threads
                    SET updated_at = now()
                    WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                    """
                ),
                {"uid": user_id, "tid": tid},
            )
            return self._row_to_message(res.fetchone())

    async def update_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        message_id: str,
        content: str | None = None,
        status: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        provider_error_code: str | None = None,
        clear_provider_error_code: bool = False,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None:
        tid = _valid_uuid(thread_id)
        mid = _valid_uuid(message_id)
        if tid is None or mid is None:
            return None

        has_changes = any(
            (
                content is not None,
                status is not None,
                provider_id is not None,
                model_id is not None,
                clear_provider_error_code,
                provider_error_code is not None,
                metadata_json is not None,
            )
        )
        if not has_changes:
            return await self.get_message(user_id=user_id, thread_id=tid, message_id=mid)

        params: dict[str, Any] = {
            "uid": user_id,
            "tid": tid,
            "mid": mid,
            "content": content,
            "status": status,
            "provider_id": provider_id,
            "model_id": model_id,
            "clear_err": clear_provider_error_code,
            "provider_error_code": provider_error_code,
            "meta_set": metadata_json is not None,
            "metadata_json": json.dumps(sanitize_metadata(metadata_json))
            if metadata_json is not None
            else "{}",
        }

        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    UPDATE app.chat_messages
                    SET content = COALESCE(:content, content),
                        status = COALESCE(:status, status),
                        provider_id = COALESCE(:provider_id, provider_id),
                        model_id = COALESCE(:model_id, model_id),
                        provider_error_code = CASE
                            WHEN :clear_err THEN NULL
                            ELSE COALESCE(:provider_error_code, provider_error_code)
                        END,
                        metadata_json = CASE
                            WHEN :meta_set THEN CAST(:metadata_json AS jsonb)
                            ELSE metadata_json
                        END
                    WHERE user_id = CAST(:uid AS uuid)
                      AND thread_id = CAST(:tid AS uuid)
                      AND message_id = CAST(:mid AS uuid)
                    RETURNING message_id, thread_id, user_id, parent_message_id, role, content,
                              status, provider_id, model_id, provider_error_code,
                              metadata_json, created_at
                    """
                ),
                params,
            )
            row = res.fetchone()
            if row is not None:
                await conn.execute(
                    text(
                        """
                        UPDATE app.chat_threads
                        SET updated_at = now()
                        WHERE user_id = CAST(:uid AS uuid) AND thread_id = CAST(:tid AS uuid)
                        """
                    ),
                    {"uid": user_id, "tid": tid},
                )
            return self._row_to_message(row) if row is not None else None

    async def create_branch_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        target_message_id: str,
        content: str,
        role: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None:
        target = await self.get_message(
            user_id=user_id,
            thread_id=thread_id,
            message_id=target_message_id,
        )
        if target is None:
            return None
        return await self.create_message(
            user_id=user_id,
            thread_id=thread_id,
            role=role or target.role,
            content=content,
            parent_message_id=target.parent_message_id,
            status="completed",
            metadata_json=metadata_json,
        )

    async def delete_all_user_data(self, *, user_id: str) -> int:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            r_msg = await conn.execute(
                text("DELETE FROM app.chat_messages WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            r_thr = await conn.execute(
                text("DELETE FROM app.chat_threads WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            r_fld = await conn.execute(
                text("DELETE FROM app.chat_folders WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            return int(r_msg.rowcount or 0) + int(r_thr.rowcount or 0) + int(r_fld.rowcount or 0)


class InMemoryChatRepository:
    """Tenant-isolated in-memory chat repository for deterministic unit/API tests."""

    def __init__(self) -> None:
        self._folders: dict[str, ChatFolderRecord] = {}
        self._threads: dict[str, ChatThreadRecord] = {}
        self._messages: dict[str, ChatMessageRecord] = {}

    async def list_folders(self, user_id: str) -> list[ChatFolderRecord]:
        items = [f for f in self._folders.values() if f.user_id == user_id]
        items.sort(key=lambda f: (f.sort_order, f.created_at))
        return items

    async def get_folder(self, user_id: str, folder_id: str) -> ChatFolderRecord | None:
        rec = self._folders.get(folder_id)
        if rec is None or rec.user_id != user_id:
            return None
        return rec

    async def create_folder(
        self,
        *,
        user_id: str,
        name: str,
        sort_order: int = 0,
    ) -> ChatFolderRecord:
        now = datetime.now(UTC)
        rec = ChatFolderRecord(
            folder_id=str(uuid.uuid4()),
            user_id=user_id,
            name=name.strip(),
            sort_order=sort_order,
            created_at=now,
            updated_at=now,
        )
        self._folders[rec.folder_id] = rec
        return rec

    async def update_folder(
        self,
        *,
        user_id: str,
        folder_id: str,
        name: str | None = None,
        sort_order: int | None = None,
    ) -> ChatFolderRecord | None:
        rec = self._folders.get(folder_id)
        if rec is None or rec.user_id != user_id:
            return None
        if name is not None:
            rec.name = name.strip()
        if sort_order is not None:
            rec.sort_order = sort_order
        rec.updated_at = datetime.now(UTC)
        return rec

    async def delete_folder(self, *, user_id: str, folder_id: str) -> bool:
        rec = self._folders.get(folder_id)
        if rec is None or rec.user_id != user_id:
            return False
        del self._folders[folder_id]
        for thread in self._threads.values():
            if thread.user_id == user_id and thread.folder_id == folder_id:
                thread.folder_id = None
        return True

    async def list_threads(
        self,
        *,
        user_id: str,
        folder_id: str | None = None,
        q: str | None = None,
        include_archived: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[ChatThreadRecord], int]:
        items = [t for t in self._threads.values() if t.user_id == user_id]
        if not include_archived:
            items = [t for t in items if t.archived_at is None]
        if folder_id is not None:
            items = [t for t in items if t.folder_id == folder_id]
        if q and q.strip():
            tokens = [tok for tok in q.strip().lower().split() if tok]
            matched: list[ChatThreadRecord] = []
            for t in items:
                title_lower = t.title.lower()
                if all(tok in title_lower for tok in tokens):
                    matched.append(t)
                    continue
                t_msgs = [
                    m
                    for m in self._messages.values()
                    if m.user_id == user_id and m.thread_id == t.thread_id
                ]
                if any(all(tok in m.content.lower() for tok in tokens) for m in t_msgs):
                    matched.append(t)
            items = matched

        items.sort(key=lambda t: (t.pinned, t.updated_at), reverse=True)
        total = len(items)
        safe_limit = max(1, min(limit, 100))
        safe_offset = max(0, offset)
        return items[safe_offset : safe_offset + safe_limit], total

    async def get_thread(self, *, user_id: str, thread_id: str) -> ChatThreadRecord | None:
        rec = self._threads.get(thread_id)
        if rec is None or rec.user_id != user_id:
            return None
        return rec

    async def create_thread(
        self,
        *,
        user_id: str,
        title: str = "New Chat",
        agent_mode: str = "general",
        folder_id: str | None = None,
    ) -> ChatThreadRecord | None:
        if folder_id is not None:
            folder = self._folders.get(folder_id)
            if folder is None or folder.user_id != user_id:
                return None
        now = datetime.now(UTC)
        rec = ChatThreadRecord(
            thread_id=str(uuid.uuid4()),
            user_id=user_id,
            folder_id=folder_id,
            title=title.strip() or "New Chat",
            agent_mode=agent_mode.strip() or "general",
            pinned=False,
            archived_at=None,
            created_at=now,
            updated_at=now,
        )
        self._threads[rec.thread_id] = rec
        return rec

    async def update_thread(
        self,
        *,
        user_id: str,
        thread_id: str,
        title: str | None = None,
        folder_id_set: bool = False,
        folder_id: str | None = None,
        pinned: bool | None = None,
        archived: bool | None = None,
    ) -> ChatThreadRecord | None:
        rec = self._threads.get(thread_id)
        if rec is None or rec.user_id != user_id:
            return None
        if folder_id_set:
            if folder_id is not None:
                folder = self._folders.get(folder_id)
                if folder is None or folder.user_id != user_id:
                    return None
            rec.folder_id = folder_id
        if title is not None:
            rec.title = title.strip()
        if pinned is not None:
            rec.pinned = pinned
        if archived is not None:
            rec.archived_at = datetime.now(UTC) if archived else None
        rec.updated_at = datetime.now(UTC)
        return rec

    async def delete_thread(self, *, user_id: str, thread_id: str) -> bool:
        rec = self._threads.get(thread_id)
        if rec is None or rec.user_id != user_id:
            return False
        del self._threads[thread_id]
        to_remove = [
            mid
            for mid, m in self._messages.items()
            if m.user_id == user_id and m.thread_id == thread_id
        ]
        for mid in to_remove:
            del self._messages[mid]
        return True

    async def list_messages(self, *, user_id: str, thread_id: str) -> list[ChatMessageRecord]:
        items = [
            m for m in self._messages.values() if m.user_id == user_id and m.thread_id == thread_id
        ]
        items.sort(key=lambda m: (m.created_at, m.message_id))
        return items

    async def get_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        message_id: str,
    ) -> ChatMessageRecord | None:
        rec = self._messages.get(message_id)
        if rec is None or rec.user_id != user_id or rec.thread_id != thread_id:
            return None
        return rec

    async def create_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        role: str,
        content: str,
        parent_message_id: str | None = None,
        status: str = "completed",
        provider_id: str | None = None,
        model_id: str | None = None,
        provider_error_code: str | None = None,
        clear_provider_error_code: bool = False,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None:
        thread = self._threads.get(thread_id)
        if thread is None or thread.user_id != user_id:
            return None
        if parent_message_id is not None:
            parent = self._messages.get(parent_message_id)
            if parent is None or parent.user_id != user_id or parent.thread_id != thread_id:
                return None
        now = datetime.now(UTC)
        rec = ChatMessageRecord(
            message_id=str(uuid.uuid4()),
            thread_id=thread_id,
            user_id=user_id,
            parent_message_id=parent_message_id,
            role=role,
            content=content,
            status=status,
            provider_id=provider_id,
            model_id=model_id,
            provider_error_code=provider_error_code,
            metadata_json=sanitize_metadata(metadata_json),
            created_at=now,
        )
        self._messages[rec.message_id] = rec
        thread.updated_at = now
        return rec

    async def update_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        message_id: str,
        content: str | None = None,
        status: str | None = None,
        provider_id: str | None = None,
        model_id: str | None = None,
        provider_error_code: str | None = None,
        clear_provider_error_code: bool = False,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None:
        rec = self._messages.get(message_id)
        if rec is None or rec.user_id != user_id or rec.thread_id != thread_id:
            return None
        if content is not None:
            rec.content = content
        if status is not None:
            rec.status = status
        if provider_id is not None:
            rec.provider_id = provider_id
        if model_id is not None:
            rec.model_id = model_id
        if clear_provider_error_code:
            rec.provider_error_code = None
        elif provider_error_code is not None:
            rec.provider_error_code = provider_error_code
        if metadata_json is not None:
            rec.metadata_json = sanitize_metadata(metadata_json)
        thread = self._threads.get(thread_id)
        if thread is not None:
            thread.updated_at = datetime.now(UTC)
        return rec

    async def create_branch_message(
        self,
        *,
        user_id: str,
        thread_id: str,
        target_message_id: str,
        content: str,
        role: str | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> ChatMessageRecord | None:
        target = await self.get_message(
            user_id=user_id,
            thread_id=thread_id,
            message_id=target_message_id,
        )
        if target is None:
            return None
        return await self.create_message(
            user_id=user_id,
            thread_id=thread_id,
            role=role or target.role,
            content=content,
            parent_message_id=target.parent_message_id,
            status="completed",
            metadata_json=metadata_json,
        )

    async def delete_all_user_data(self, *, user_id: str) -> int:
        m_ids = [k for k, v in self._messages.items() if v.user_id == user_id]
        t_ids = [k for k, v in self._threads.items() if v.user_id == user_id]
        f_ids = [k for k, v in self._folders.items() if v.user_id == user_id]
        for k in m_ids:
            self._messages.pop(k, None)
        for k in t_ids:
            self._threads.pop(k, None)
        for k in f_ids:
            self._folders.pop(k, None)
        return len(m_ids) + len(t_ids) + len(f_ids)
