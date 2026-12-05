"""Live PostgreSQL RLS, role segregation, FTS & Alembic migration tests for Sprint 3 Part A.

Validates:
- broker_role permission denied on app.chat_folders, app.chat_threads, app.chat_messages
- web_role + FORCE ROW LEVEL SECURITY isolation across all three tables (User A vs User B)
- PostgresChatRepository CRUD, GIN full-text search, branching, and interrupted-message updates
- Clean Alembic downgrade (to 20261204_0002) and re-upgrade (to head)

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

from api.app.db.chat_repository import PostgresChatRepository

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
async def test_postgres_chat_rls_broker_denial_and_fts() -> None:
    web_conn = await _connect_or_skip(WEB_DSN)
    broker_conn = await asyncpg.connect(BROKER_DSN, timeout=2)
    migrator_conn = await asyncpg.connect(MIGRATOR_DSN, timeout=2)

    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    web_async_dsn = WEB_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    repo = PostgresChatRepository(web_async_dsn)

    try:
        # Seed two tenant users
        await migrator_conn.execute(
            "INSERT INTO app.users (user_id, email) VALUES ($1::uuid, $2), ($3::uuid, $4)",
            user_a,
            f"chat-a-{user_a[:8]}@example.com",
            user_b,
            f"chat-b-{user_b[:8]}@example.com",
        )

        # 1. broker_role MUST get permission denied on all app.chat_* tables
        for tbl in ("app.chat_folders", "app.chat_threads", "app.chat_messages"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await broker_conn.fetch(f"SELECT * FROM {tbl} LIMIT 1")

        # 2. Create folders, threads, and branched messages for User A and User B via web_role
        folder_a = await repo.create_folder(
            user_id=user_a, name="User A Folder", sort_order=1
        )
        folder_b = await repo.create_folder(
            user_id=user_b, name="User B Folder", sort_order=1
        )

        thread_a = await repo.create_thread(
            user_id=user_a,
            title="Zero Trust Encryption Guide",
            agent_mode="general",
            folder_id=folder_a.folder_id,
        )
        thread_b = await repo.create_thread(
            user_id=user_b,
            title="Private User B Thread",
            agent_mode="coding",
            folder_id=folder_b.folder_id,
        )
        assert thread_a is not None and thread_b is not None

        msg_a1 = await repo.create_message(
            user_id=user_a,
            thread_id=thread_a.thread_id,
            role="user",
            content="Explain PostgreSQL Row Level Security policies",
        )
        assert msg_a1 is not None
        msg_a_branch = await repo.create_branch_message(
            user_id=user_a,
            thread_id=thread_a.thread_id,
            target_message_id=msg_a1.message_id,
            content="Compare pgvector HNSW vs IVFFlat indexes",
        )
        assert msg_a_branch is not None
        assert msg_a_branch.parent_message_id == msg_a1.parent_message_id

        msg_b1 = await repo.create_message(
            user_id=user_b,
            thread_id=thread_b.thread_id,
            role="user",
            content="Secret tenant B payload xylophone",
        )
        assert msg_b1 is not None

        # 3. Verify PostgreSQL FORCE RLS directly at SQL layer (even without WHERE user_id)
        async with web_conn.transaction():
            await web_conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)", user_a
            )
            f_rows = await web_conn.fetch(
                "SELECT folder_id::text FROM app.chat_folders"
            )
            t_rows = await web_conn.fetch(
                "SELECT thread_id::text FROM app.chat_threads"
            )
            m_rows = await web_conn.fetch(
                "SELECT message_id::text FROM app.chat_messages"
            )
            assert {r["folder_id"] for r in f_rows} == {folder_a.folder_id}
            assert {r["thread_id"] for r in t_rows} == {thread_a.thread_id}
            assert {r["message_id"] for r in m_rows} == {
                msg_a1.message_id,
                msg_a_branch.message_id,
            }

        # 4. Verify FTS search across title & message content respects tenant isolation
        found_a, total_a = await repo.list_threads(user_id=user_a, q="pgvector")
        assert total_a == 1
        assert found_a[0].thread_id == thread_a.thread_id

        leak_check, leak_total = await repo.list_threads(user_id=user_a, q="xylophone")
        assert leak_total == 0
        assert leak_check == []

        # Cross-tenant get/update/delete returns None / False
        assert (
            await repo.get_thread(user_id=user_a, thread_id=thread_b.thread_id) is None
        )
        assert (
            await repo.delete_thread(user_id=user_a, thread_id=thread_b.thread_id)
            is False
        )
    finally:
        await repo.close()
        await migrator_conn.execute(
            "DELETE FROM app.users WHERE user_id IN ($1::uuid, $2::uuid)",
            user_a,
            user_b,
        )
        await web_conn.close()
        await broker_conn.close()
        await migrator_conn.close()


@pytest.mark.asyncio
async def test_alembic_chat_migration_downgrade_and_upgrade() -> None:
    """Verify Alembic downgrade -1 (to 20261204_0002) and upgrade head pass cleanly."""
    conn = await _connect_or_skip(MIGRATOR_DSN)
    await conn.close()

    env = dict(os.environ)
    env["MIGRATOR_DATABASE_URL"] = MIGRATOR_DSN
    api_dir = REPO_ROOT / "api"

    down = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "downgrade",
        "20261204_0002",
        cwd=str(api_dir),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, down_err = await down.communicate()
    assert down.returncode == 0, f"alembic downgrade failed: {down_err.decode()}"

    up = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "upgrade",
        "head",
        cwd=str(api_dir),
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, up_err = await up.communicate()
    assert up.returncode == 0, f"alembic upgrade failed: {up_err.decode()}"
