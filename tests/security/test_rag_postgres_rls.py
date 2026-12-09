"""Live PostgreSQL pgvector RLS, role segregation & Alembic migration tests for Sprint 5 Part A.

Validates:
- broker_role permission denied on app.rag_documents and app.rag_chunks
- web_role + FORCE ROW LEVEL SECURITY isolation across both tables (identical query vectors)
- PostgresRagRepository vector similarity retrieval strictly scoped to user_id
- Clean Alembic downgrade (to 20261205_0004) and re-upgrade (to head 20261209_0005)

Automatically executes when Postgres is reachable and is mandatory when REQUIRE_POSTGRES_TESTS=1.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest

from api.app.db.media_repository import PostgresMediaRepository
from api.app.db.rag_repository import PostgresRagRepository, RagChunkInput

MIGRATOR_DSN = os.getenv(
    "TEST_MIGRATOR_DSN",
    "postgresql://velqora_migrator:CHANGE_ME_LOCAL_ONLY@localhost:5432/velqora",
)
BROKER_DSN = os.getenv(
    "TEST_BROKER_DSN",
    "postgresql://broker_role:CHANGE_ME_LOCAL_ONLY@localhost:5432/velqora",
)
WEB_DSN = os.getenv(
    "TEST_WEB_DSN",
    "postgresql://web_role:CHANGE_ME_LOCAL_ONLY@localhost:5432/velqora",
)
REQUIRE_PG = os.getenv("REQUIRE_POSTGRES_TESTS") == "1"
REPO_ROOT = Path(__file__).resolve().parents[2]


async def _connect_or_skip(dsn: str) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(dsn, timeout=2)
    except Exception as exc:
        if REQUIRE_PG:
            raise AssertionError(
                f"REQUIRE_POSTGRES_TESTS=1 but Postgres unreachable: {exc}"
            ) from exc
        pytest.skip(f"Live PostgreSQL not running locally: {exc}")


@pytest.mark.asyncio
async def test_postgres_rag_pgvector_rls_and_broker_denial() -> None:
    web_conn = await _connect_or_skip(WEB_DSN)
    broker_conn = await asyncpg.connect(BROKER_DSN, timeout=2)
    migrator_conn = await asyncpg.connect(MIGRATOR_DSN, timeout=2)

    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    asset_b = str(uuid.uuid4())
    doc_b = str(uuid.uuid4())
    web_async_dsn = WEB_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    media_repo = PostgresMediaRepository(web_async_dsn)
    rag_repo = PostgresRagRepository(web_async_dsn)

    try:
        await migrator_conn.execute(
            "INSERT INTO app.users (user_id, email) VALUES ($1::uuid, $2), ($3::uuid, $4)",
            user_a,
            f"rag-rls-a-{user_a[:8]}@example.com",
            user_b,
            f"rag-rls-b-{user_b[:8]}@example.com",
        )

        # 1. broker_role MUST get permission denied on app.rag_documents & app.rag_chunks
        for tbl in ("app.rag_documents", "app.rag_chunks"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await broker_conn.fetch(f"SELECT * FROM {tbl} LIMIT 1")

        # 2. Insert clean asset & pgvector document+chunk under User B
        await media_repo.create_asset(
            asset_id=asset_b,
            user_id=user_b,
            studio_type="upload",
            direction="uploaded",
            object_key=f"users/{user_b}/{asset_b}/secret.txt",
            original_filename="secret.txt",
            mime_type="text/plain",
            byte_size=64,
            sha256_hex="b" * 64,
            scan_status="clean",
        )
        identical_vec = [1.0] + [0.0] * 767
        await rag_repo.create_document_with_chunks(
            document_id=doc_b,
            user_id=user_b,
            asset_id=asset_b,
            thread_id=None,
            title="User B Confidential Paper",
            mime_type="text/plain",
            page_count=1,
            embedding_provider="google-ai-studio",
            embedding_model="gemini-embedding-001",
            chunks=[
                RagChunkInput(
                    chunk_index=0,
                    page_number=1,
                    section_heading="Confidential",
                    content="Proprietary User B formula 9981",
                    token_estimate=10,
                    embedding=identical_vec,
                )
            ],
        )

        # 3. User A queries with the EXACT identical vector -> ZERO chunks returned!
        matches_a = await rag_repo.search_chunks(
            user_id=user_a,
            query_embedding=identical_vec,
            top_k=5,
        )
        assert matches_a == []

        # 4. User B retrieves their own chunk with similarity ~ 1.0
        matches_b = await rag_repo.search_chunks(
            user_id=user_b,
            query_embedding=identical_vec,
            top_k=5,
        )
        assert len(matches_b) == 1
        assert matches_b[0].document_id == doc_b
        assert matches_b[0].similarity_score >= 0.99

        # 5. Verify FORCE RLS directly at raw SQL layer under web_role
        async with web_conn.transaction():
            await web_conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)", user_a
            )
            raw_docs_a = await web_conn.fetch(
                "SELECT document_id FROM app.rag_documents"
            )
            raw_chunks_a = await web_conn.fetch("SELECT chunk_id FROM app.rag_chunks")
            assert raw_docs_a == []
            assert raw_chunks_a == []

        assert (
            await rag_repo.delete_document(user_id=user_a, document_id=doc_b) is False
        )
        assert await rag_repo.delete_document(user_id=user_b, document_id=doc_b) is True
    finally:
        await migrator_conn.execute(
            "DELETE FROM app.users WHERE user_id IN ($1::uuid, $2::uuid)",
            user_a,
            user_b,
        )
        await rag_repo.close()
        await media_repo.close()
        await web_conn.close()
        await broker_conn.close()
        await migrator_conn.close()


@pytest.mark.asyncio
async def test_alembic_rag_migration_downgrade_and_upgrade() -> None:
    conn = await _connect_or_skip(MIGRATOR_DSN)
    await conn.close()

    env = dict(os.environ)
    env["MIGRATOR_DATABASE_URL"] = MIGRATOR_DSN
    alembic_dir = REPO_ROOT / "api"

    for args in (
        [sys.executable, "-m", "alembic", "downgrade", "20261205_0004"],
        [sys.executable, "-m", "alembic", "upgrade", "head"],
    ):
        proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(alembic_dir),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout_b, stderr_b = await proc.communicate()
        assert proc.returncode == 0, (
            f"Alembic {' '.join(args)} failed: {stdout_b.decode()} {stderr_b.decode()}"
        )
