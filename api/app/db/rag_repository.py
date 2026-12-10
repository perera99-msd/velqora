"""Tenant-isolated pgvector RAG documents & chunks repository (Zone 3, web_role + FORCE RLS)."""

from __future__ import annotations

import json
import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from ..core.redaction import redact_string

RAG_EMBEDDING_DIM = 768


def _valid_uuid(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError):
        return None


def normalize_vector_768(raw: Sequence[float]) -> list[float]:
    """Project or pad any embedding vector to 768 dims and L2-normalize for cosine indexing."""
    if not raw:
        out = [0.0] * RAG_EMBEDDING_DIM
        out[0] = 1.0
        return out

    vec = [0.0] * RAG_EMBEDDING_DIM
    if len(raw) == RAG_EMBEDDING_DIM:
        vec = [float(v) for v in raw]
    elif len(raw) > RAG_EMBEDDING_DIM:
        # Fold higher-dimensional vectors deterministically into 768 bins
        for idx, val in enumerate(raw):
            vec[idx % RAG_EMBEDDING_DIM] += float(val)
    else:
        for idx, val in enumerate(raw):
            vec[idx] = float(val)

    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


def _format_pgvector(vec: Sequence[float]) -> str:
    normed = normalize_vector_768(vec)
    return "[" + ",".join(f"{v:.6f}" for v in normed) + "]"


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return max(-1.0, min(1.0, dot / (na * nb)))


def _sanitize_metadata(meta: dict[str, Any] | None) -> dict[str, Any]:
    if not meta:
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in meta.items():
        ks = redact_string(str(k))
        if isinstance(v, str):
            cleaned[ks] = redact_string(v)
        elif isinstance(v, (int, float, bool)) or v is None:
            cleaned[ks] = v
        else:
            cleaned[ks] = redact_string(json.dumps(v))
    return cleaned


@dataclass
class RagDocumentRecord:
    document_id: str
    user_id: str
    asset_id: str
    thread_id: str | None
    title: str
    mime_type: str
    page_count: int
    chunk_count: int
    embedding_provider: str
    embedding_model: str
    status: str
    created_at: datetime
    updated_at: datetime

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "asset_id": self.asset_id,
            "thread_id": self.thread_id,
            "title": self.title,
            "mime_type": self.mime_type,
            "page_count": self.page_count,
            "chunk_count": self.chunk_count,
            "embedding_provider": self.embedding_provider,
            "embedding_model": self.embedding_model,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }


@dataclass(frozen=True)
class RagChunkInput:
    chunk_index: int
    page_number: int
    section_heading: str | None
    content: str
    token_estimate: int
    embedding: list[float]
    metadata_json: dict[str, Any] = field(default_factory=dict)


@dataclass
class RagChunkMatch:
    chunk_id: str
    document_id: str
    document_title: str
    chunk_index: int
    page_number: int
    section_heading: str | None
    content: str
    similarity_score: float


class RagRepository(Protocol):
    """Contract for tenant-isolated RAG document & pgvector chunk storage."""

    async def create_document_with_chunks(
        self,
        *,
        document_id: str,
        user_id: str,
        asset_id: str,
        thread_id: str | None,
        title: str,
        mime_type: str,
        page_count: int,
        embedding_provider: str,
        embedding_model: str,
        chunks: Sequence[RagChunkInput],
    ) -> RagDocumentRecord: ...

    async def list_documents(self, *, user_id: str) -> list[RagDocumentRecord]: ...

    async def delete_all_user_documents(self, *, user_id: str) -> int: ...

    async def get_document(
        self,
        *,
        user_id: str,
        document_id: str,
    ) -> RagDocumentRecord | None: ...

    async def delete_document(self, *, user_id: str, document_id: str) -> bool: ...

    async def search_chunks(
        self,
        *,
        user_id: str,
        query_embedding: Sequence[float],
        document_ids: Sequence[str] | None = None,
        top_k: int = 6,
    ) -> list[RagChunkMatch]: ...


class PostgresRagRepository:
    """Async PostgreSQL pgvector repository enforcing explicit user_id + FORCE RLS."""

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
    def _row_to_doc(row: Any) -> RagDocumentRecord:
        return RagDocumentRecord(
            document_id=str(row.document_id),
            user_id=str(row.user_id),
            asset_id=str(row.asset_id),
            thread_id=str(row.thread_id) if row.thread_id is not None else None,
            title=str(row.title),
            mime_type=str(row.mime_type),
            page_count=int(row.page_count),
            chunk_count=int(row.chunk_count),
            embedding_provider=str(row.embedding_provider),
            embedding_model=str(row.embedding_model),
            status=str(row.status),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    async def create_document_with_chunks(
        self,
        *,
        document_id: str,
        user_id: str,
        asset_id: str,
        thread_id: str | None,
        title: str,
        mime_type: str,
        page_count: int,
        embedding_provider: str,
        embedding_model: str,
        chunks: Sequence[RagChunkInput],
    ) -> RagDocumentRecord:
        valid_tid = _valid_uuid(thread_id)
        safe_title = redact_string(title.strip())[:255] or "Untitled Document"
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            doc_res = await conn.execute(
                text(
                    """
                    INSERT INTO app.rag_documents (
                        document_id, user_id, asset_id, thread_id, title, mime_type,
                        page_count, chunk_count, embedding_provider, embedding_model, status
                    )
                    VALUES (
                        CAST(:did AS uuid), CAST(:uid AS uuid), CAST(:aid AS uuid),
                        CAST(:tid AS uuid), :title, :mime_type,
                        :page_count, :chunk_count, :emb_prov, :emb_model, 'ready'
                    )
                    RETURNING document_id, user_id, asset_id, thread_id, title, mime_type,
                              page_count, chunk_count, embedding_provider, embedding_model,
                              status, created_at, updated_at
                    """
                ),
                {
                    "did": document_id,
                    "uid": user_id,
                    "aid": asset_id,
                    "tid": valid_tid,
                    "title": safe_title,
                    "mime_type": mime_type,
                    "page_count": max(0, page_count),
                    "chunk_count": len(chunks),
                    "emb_prov": embedding_provider,
                    "emb_model": embedding_model,
                },
            )
            doc_row = doc_res.fetchone()

            for ch in chunks:
                cid = str(uuid.uuid4())
                safe_content = redact_string(ch.content)
                safe_heading = (
                    redact_string(ch.section_heading)[:255] if ch.section_heading else None
                )
                safe_meta = json.dumps(_sanitize_metadata(ch.metadata_json))
                await conn.execute(
                    text(
                        """
                        INSERT INTO app.rag_chunks (
                            chunk_id, document_id, user_id, chunk_index, page_number,
                            section_heading, content, token_estimate, embedding, metadata_json
                        )
                        VALUES (
                            CAST(:cid AS uuid), CAST(:did AS uuid), CAST(:uid AS uuid),
                            :cidx, :pnum, :heading, :content, :tok_est,
                            CAST(CAST(:emb AS text) AS vector), CAST(:meta AS jsonb)
                        )
                        """
                    ),
                    {
                        "cid": cid,
                        "did": document_id,
                        "uid": user_id,
                        "cidx": ch.chunk_index,
                        "pnum": max(1, ch.page_number),
                        "heading": safe_heading,
                        "content": safe_content,
                        "tok_est": max(0, ch.token_estimate),
                        "emb": _format_pgvector(ch.embedding),
                        "meta": safe_meta,
                    },
                )
            return self._row_to_doc(doc_row)

    async def list_documents(self, *, user_id: str) -> list[RagDocumentRecord]:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT document_id, user_id, asset_id, thread_id, title, mime_type,
                           page_count, chunk_count, embedding_provider, embedding_model,
                           status, created_at, updated_at
                    FROM app.rag_documents
                    WHERE user_id = CAST(:uid AS uuid)
                    ORDER BY created_at DESC, document_id DESC
                    """
                ),
                {"uid": user_id},
            )
            return [self._row_to_doc(r) for r in res.fetchall()]

    async def get_document(
        self,
        *,
        user_id: str,
        document_id: str,
    ) -> RagDocumentRecord | None:
        valid_did = _valid_uuid(document_id)
        if valid_did is None:
            return None
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    SELECT document_id, user_id, asset_id, thread_id, title, mime_type,
                           page_count, chunk_count, embedding_provider, embedding_model,
                           status, created_at, updated_at
                    FROM app.rag_documents
                    WHERE user_id = CAST(:uid AS uuid) AND document_id = CAST(:did AS uuid)
                    """
                ),
                {"uid": user_id, "did": valid_did},
            )
            row = res.fetchone()
            return self._row_to_doc(row) if row is not None else None

    async def delete_document(self, *, user_id: str, document_id: str) -> bool:
        valid_did = _valid_uuid(document_id)
        if valid_did is None:
            return False
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text(
                    """
                    DELETE FROM app.rag_documents
                    WHERE user_id = CAST(:uid AS uuid) AND document_id = CAST(:did AS uuid)
                    RETURNING document_id
                    """
                ),
                {"uid": user_id, "did": valid_did},
            )
            return res.fetchone() is not None

    async def search_chunks(
        self,
        *,
        user_id: str,
        query_embedding: Sequence[float],
        document_ids: Sequence[str] | None = None,
        top_k: int = 6,
    ) -> list[RagChunkMatch]:
        clamped_k = max(1, min(top_k, 50))
        qvec = _format_pgvector(query_embedding)
        valid_dids: list[str] | None = None
        if document_ids is not None:
            valid_dids = [d for d in (_valid_uuid(raw) for raw in document_ids) if d is not None]
            if not valid_dids:
                return []

        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            if valid_dids is not None:
                res = await conn.execute(
                    text(
                        """
                        SELECT c.chunk_id, c.document_id, d.title AS document_title,
                               c.chunk_index, c.page_number, c.section_heading, c.content,
                               (
                                   1.0 - (c.embedding <=> CAST(CAST(:qvec AS text) AS vector))
                               ) AS similarity_score
                        FROM app.rag_chunks c
                        JOIN app.rag_documents d
                          ON d.document_id = c.document_id
                         AND d.user_id = CAST(:uid AS uuid)
                        WHERE c.user_id = CAST(:uid AS uuid)
                          AND c.document_id = ANY(CAST(CAST(:dids AS text[]) AS uuid[]))
                        ORDER BY c.embedding <=> CAST(CAST(:qvec AS text) AS vector) ASC
                        LIMIT :lim
                        """
                    ),
                    {"uid": user_id, "qvec": qvec, "dids": valid_dids, "lim": clamped_k},
                )
            else:
                res = await conn.execute(
                    text(
                        """
                        SELECT c.chunk_id, c.document_id, d.title AS document_title,
                               c.chunk_index, c.page_number, c.section_heading, c.content,
                               (
                                   1.0 - (c.embedding <=> CAST(CAST(:qvec AS text) AS vector))
                               ) AS similarity_score
                        FROM app.rag_chunks c
                        JOIN app.rag_documents d
                          ON d.document_id = c.document_id
                         AND d.user_id = CAST(:uid AS uuid)
                        WHERE c.user_id = CAST(:uid AS uuid)
                        ORDER BY c.embedding <=> CAST(CAST(:qvec AS text) AS vector) ASC
                        LIMIT :lim
                        """
                    ),
                    {"uid": user_id, "qvec": qvec, "lim": clamped_k},
                )
            return [
                RagChunkMatch(
                    chunk_id=str(r.chunk_id),
                    document_id=str(r.document_id),
                    document_title=str(r.document_title),
                    chunk_index=int(r.chunk_index),
                    page_number=int(r.page_number),
                    section_heading=str(r.section_heading) if r.section_heading else None,
                    content=str(r.content),
                    similarity_score=round(float(r.similarity_score), 4),
                )
                for r in res.fetchall()
            ]

    async def delete_all_user_documents(self, *, user_id: str) -> int:
        async with self._engine.begin() as conn:
            await self._set_rls_user(conn, user_id)
            res = await conn.execute(
                text("DELETE FROM app.rag_documents WHERE user_id = CAST(:uid AS uuid)"),
                {"uid": user_id},
            )
            return int(res.rowcount or 0)


@dataclass
class _StoredChunk:
    chunk_id: str
    document_id: str
    user_id: str
    chunk_index: int
    page_number: int
    section_heading: str | None
    content: str
    token_estimate: int
    embedding: list[float]
    metadata_json: dict[str, Any]


class InMemoryRagRepository:
    """Tenant-isolated in-memory pgvector double for deterministic unit/security tests."""

    def __init__(self) -> None:
        self._docs: dict[str, RagDocumentRecord] = {}
        self._chunks: list[_StoredChunk] = []

    async def create_document_with_chunks(
        self,
        *,
        document_id: str,
        user_id: str,
        asset_id: str,
        thread_id: str | None,
        title: str,
        mime_type: str,
        page_count: int,
        embedding_provider: str,
        embedding_model: str,
        chunks: Sequence[RagChunkInput],
    ) -> RagDocumentRecord:
        now = datetime.now(UTC)
        rec = RagDocumentRecord(
            document_id=document_id,
            user_id=user_id,
            asset_id=asset_id,
            thread_id=_valid_uuid(thread_id),
            title=redact_string(title.strip())[:255] or "Untitled Document",
            mime_type=mime_type,
            page_count=max(0, page_count),
            chunk_count=len(chunks),
            embedding_provider=embedding_provider,
            embedding_model=embedding_model,
            status="ready",
            created_at=now,
            updated_at=now,
        )
        self._docs[rec.document_id] = rec
        for ch in chunks:
            self._chunks.append(
                _StoredChunk(
                    chunk_id=str(uuid.uuid4()),
                    document_id=rec.document_id,
                    user_id=user_id,
                    chunk_index=ch.chunk_index,
                    page_number=max(1, ch.page_number),
                    section_heading=(
                        redact_string(ch.section_heading)[:255] if ch.section_heading else None
                    ),
                    content=redact_string(ch.content),
                    token_estimate=max(0, ch.token_estimate),
                    embedding=normalize_vector_768(ch.embedding),
                    metadata_json=_sanitize_metadata(ch.metadata_json),
                )
            )
        return rec

    async def list_documents(self, *, user_id: str) -> list[RagDocumentRecord]:
        docs = [d for d in self._docs.values() if d.user_id == user_id]
        docs.sort(key=lambda d: (d.created_at, d.document_id), reverse=True)
        return docs

    async def get_document(
        self,
        *,
        user_id: str,
        document_id: str,
    ) -> RagDocumentRecord | None:
        doc = self._docs.get(document_id)
        if doc is None or doc.user_id != user_id:
            return None
        return doc

    async def delete_document(self, *, user_id: str, document_id: str) -> bool:
        doc = self._docs.get(document_id)
        if doc is None or doc.user_id != user_id:
            return False
        del self._docs[document_id]
        self._chunks = [
            c for c in self._chunks if not (c.user_id == user_id and c.document_id == document_id)
        ]
        return True

    async def search_chunks(
        self,
        *,
        user_id: str,
        query_embedding: Sequence[float],
        document_ids: Sequence[str] | None = None,
        top_k: int = 6,
    ) -> list[RagChunkMatch]:
        clamped_k = max(1, min(top_k, 50))
        q_norm = normalize_vector_768(query_embedding)
        allowed_dids = set(document_ids) if document_ids is not None else None
        matches: list[RagChunkMatch] = []
        for ch in self._chunks:
            if ch.user_id != user_id:
                continue
            if allowed_dids is not None and ch.document_id not in allowed_dids:
                continue
            doc = self._docs.get(ch.document_id)
            if doc is None or doc.user_id != user_id:
                continue
            sim = _cosine_similarity(q_norm, ch.embedding)
            matches.append(
                RagChunkMatch(
                    chunk_id=ch.chunk_id,
                    document_id=ch.document_id,
                    document_title=doc.title,
                    chunk_index=ch.chunk_index,
                    page_number=ch.page_number,
                    section_heading=ch.section_heading,
                    content=ch.content,
                    similarity_score=round(sim, 4),
                )
            )
        matches.sort(key=lambda m: (-m.similarity_score, m.chunk_index))
        return matches[:clamped_k]

    async def delete_all_user_documents(self, *, user_id: str) -> int:
        d_ids = [k for k, v in self._docs.items() if v.user_id == user_id]
        for k in d_ids:
            self._docs.pop(k, None)
        self._chunks = [c for c in self._chunks if c.user_id != user_id]
        return len(d_ids)
