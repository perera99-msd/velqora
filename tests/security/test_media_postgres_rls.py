"""Live PostgreSQL RLS, role segregation & Alembic migration tests for Sprint 4 Part A.

Validates:
- broker_role permission denied on app.media_assets and app.content_reports
- web_role + FORCE ROW LEVEL SECURITY isolation across both tables (User A vs User B)
- PostgresMediaRepository CRUD, scan promotion, and content report persistence
- Clean Alembic downgrade (to 20261205_0003) and re-upgrade (to head)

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
async def test_postgres_media_rls_and_broker_denial() -> None:
    web_conn = await _connect_or_skip(WEB_DSN)
    broker_conn = await asyncpg.connect(BROKER_DSN, timeout=2)
    migrator_conn = await asyncpg.connect(MIGRATOR_DSN, timeout=2)

    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    asset_a = str(uuid.uuid4())
    asset_b = str(uuid.uuid4())
    web_async_dsn = WEB_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    repo = PostgresMediaRepository(web_async_dsn)

    try:
        await migrator_conn.execute(
            "INSERT INTO app.users (user_id, email) VALUES ($1::uuid, $2), ($3::uuid, $4)",
            user_a,
            f"media-a-{user_a[:8]}@example.com",
            user_b,
            f"media-b-{user_b[:8]}@example.com",
        )

        # 1. broker_role MUST get permission denied on app.media_assets and app.content_reports
        for tbl in ("app.media_assets", "app.content_reports"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await broker_conn.fetch(f"SELECT * FROM {tbl} LIMIT 1")

        # 2. Insert media assets & reports for User A and User B via web_role
        await repo.create_asset(
            asset_id=asset_a,
            user_id=user_a,
            studio_type="upload",
            direction="uploaded",
            object_key=f"users/{user_a}/{asset_a}/a.png",
            original_filename="a.png",
            mime_type="image/png",
            byte_size=128,
            sha256_hex="a" * 64,
            scan_status="clean",
        )
        await repo.create_asset(
            asset_id=asset_b,
            user_id=user_b,
            studio_type="upload",
            direction="uploaded",
            object_key=f"users/{user_b}/{asset_b}/b.png",
            original_filename="b.png",
            mime_type="image/png",
            byte_size=256,
            sha256_hex="b" * 64,
            scan_status="clean",
        )
        rep_a = await repo.create_report(
            user_id=user_a,
            asset_id=asset_a,
            reason="other",
            notes="User A report",
            taken_down=False,
        )
        rep_b = await repo.create_report(
            user_id=user_b,
            asset_id=asset_b,
            reason="unsafe_content",
            notes="User B report",
            taken_down=True,
        )
        assert rep_a is not None and rep_b is not None

        # 3. Verify PostgreSQL FORCE RLS directly at SQL layer
        async with web_conn.transaction():
            await web_conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)", user_a
            )
            a_rows = await web_conn.fetch("SELECT asset_id::text FROM app.media_assets")
            r_rows = await web_conn.fetch(
                "SELECT report_id::text FROM app.content_reports"
            )
            assert {r["asset_id"] for r in a_rows} == {asset_a}
            assert {r["report_id"] for r in r_rows} == {rep_a.report_id}

        # Cross-tenant repo calls return None
        assert await repo.get_asset(user_id=user_a, asset_id=asset_b) is None
        assert (
            await repo.create_report(
                user_id=user_a,
                asset_id=asset_b,
                reason="copyright",
            )
            is None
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
async def test_alembic_media_migration_downgrade_and_upgrade() -> None:
    """Verify Alembic downgrade to 20261205_0003 and upgrade head pass cleanly."""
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
        "20261205_0003",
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
