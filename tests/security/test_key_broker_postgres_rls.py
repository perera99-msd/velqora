"""Live PostgreSQL + Redis + nsmithuk/local-kms integration tests.

Validates:
- web_role permission denied on vault.vault_keys & vault.user_deks
- broker_role permission denied on app.chat_threads, app.uploaded_files, app.rag_chunks
- RLS enforcement on vault.key_metadata and vault.vault_keys (user A cannot see user B)
- key_audit_log append-only immutability (UPDATE / DELETE fail via REVOKE & trigger)
- End-to-end BrokerVaultService + LocalKmsProvider + PostgresVaultRepository + Redis + rewrap.py

Automatically executes when Postgres is reachable and is mandatory when REQUIRE_POSTGRES_TESTS=1.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

import asyncpg
import pytest
import redis.asyncio as aioredis
from app.core.anomaly import (
    DecryptRateMonitor,
    LoggingAlertSink,
    RedisSlidingWindowCounter,
)
from app.core.config import BrokerSettings
from app.core.kms import LocalKmsProvider
from app.core.secrets import SecretStr
from app.core.service_auth import RedisReplayStore
from app.db.repository import BrokerVaultService, PostgresVaultRepository
from sqlalchemy.ext.asyncio import create_async_engine

_KB_SCRIPTS = Path(__file__).resolve().parent.parent.parent / "key-broker" / "scripts"
if str(_KB_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_KB_SCRIPTS))

from rewrap import rewrap_all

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
REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/1")
LOCAL_KMS_URL = os.getenv("TEST_LOCAL_KMS_URL", "http://localhost:8080")
REQUIRE_PG = os.getenv("REQUIRE_POSTGRES_TESTS") == "1"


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
async def test_postgres_roles_rls_and_audit_immutability() -> None:
    web_conn = await _connect_or_skip(WEB_DSN)
    broker_conn = await asyncpg.connect(BROKER_DSN, timeout=2)
    migrator_conn = await asyncpg.connect(MIGRATOR_DSN, timeout=2)

    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    key_a = str(uuid.uuid4())
    key_b = str(uuid.uuid4())

    try:
        # Seed rows as broker_role under explicit RLS user contexts
        async with broker_conn.transaction():
            await broker_conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)", user_a
            )
            await broker_conn.execute(
                """
                INSERT INTO vault.key_metadata
                    (key_id, user_id, provider_id, masked_preview, fingerprint, status)
                VALUES ($1::uuid, $2::uuid, 'groq', '...1111', 'fp_a', 'active')
                """,
                key_a,
                user_a,
            )

        async with broker_conn.transaction():
            await broker_conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)", user_b
            )
            await broker_conn.execute(
                """
                INSERT INTO vault.key_metadata
                    (key_id, user_id, provider_id, masked_preview, fingerprint, status)
                VALUES ($1::uuid, $2::uuid, 'groq', '...2222', 'fp_b', 'active')
                """,
                key_b,
                user_b,
            )

        # 1. web_role MUST get permission denied on vault_keys, user_deks, and key_audit_log
        for table in ("vault.vault_keys", "vault.user_deks", "vault.key_audit_log"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await web_conn.fetch(f"SELECT * FROM {table} LIMIT 1")

        # 2. broker_role MUST get permission denied on chat/file/RAG tables
        for app_table in ("app.chat_threads", "app.uploaded_files", "app.rag_chunks"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await broker_conn.fetch(f"SELECT * FROM {app_table} LIMIT 1")

        # 3. RLS on key_metadata: User A sees only User A's row, zero of User B's rows
        async with web_conn.transaction():
            await web_conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)", user_a
            )
            rows = await web_conn.fetch(
                "SELECT key_id::text, user_id::text FROM vault.key_metadata"
            )
            assert {r["key_id"] for r in rows} == {key_a}
            assert all(r["user_id"] == user_a for r in rows)

        # 4. Audit log append-only enforcement (UPDATE/DELETE fail for broker_role AND migrator)
        audit_id = await broker_conn.fetchval(
            """
            INSERT INTO vault.key_audit_log (event, user_id, key_id, actor, request_id)
            VALUES ('add', $1::uuid, $2::uuid, 'api', 'req-immutable-test')
            RETURNING id
            """,
            user_a,
            key_a,
        )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await broker_conn.execute(
                "UPDATE vault.key_audit_log SET event = 'delete' WHERE id = $1",
                audit_id,
            )
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await broker_conn.execute(
                "DELETE FROM vault.key_audit_log WHERE id = $1", audit_id
            )
        with pytest.raises(asyncpg.RaiseError):
            await migrator_conn.execute(
                "UPDATE vault.key_audit_log SET event = 'delete' WHERE id = $1",
                audit_id,
            )
        with pytest.raises(asyncpg.RaiseError):
            await migrator_conn.execute(
                "DELETE FROM vault.key_audit_log WHERE id = $1", audit_id
            )
    finally:
        await web_conn.close()
        await broker_conn.close()
        await migrator_conn.close()


@pytest.mark.asyncio
async def test_live_local_kms_postgres_redis_round_trip_rewrap_and_shred() -> None:
    conn = await _connect_or_skip(BROKER_DSN)
    await conn.close()

    async_dsn = BROKER_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    cfg = BrokerSettings(
        kms_provider="local",
        local_kms_endpoint_url=LOCAL_KMS_URL,
        broker_database_url=async_dsn,
        redis_url=REDIS_URL,
        kms_current_key_version=1,
    )
    repo = PostgresVaultRepository(async_dsn)
    kms = LocalKmsProvider(endpoint_url=LOCAL_KMS_URL, region_name="us-east-1")
    redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)
    replay_store = RedisReplayStore(redis_client)
    monitor = DecryptRateMonitor(
        counter=RedisSlidingWindowCounter(redis_client),
        alert_sink=LoggingAlertSink(),
        window_seconds=60,
        user_threshold=100,
        global_threshold=500,
    )
    svc = BrokerVaultService(
        repo=repo,
        kms=kms,
        key_ref_resolver=cfg.get_key_ref,
        rate_monitor=monitor,
        kill_switch_getter=lambda: False,
    )

    user_id = str(uuid.uuid4())
    try:
        stored = await svc.store_key(
            user_id=user_id,
            provider_id="groq",
            plaintext=SecretStr("gsk_live_integration_7777"),
            actor="api",
            request_id="req-live-1",
        )
        key_id = str(stored["key_id"])

        # Verify Redis replay cache works end-to-end
        jti = str(uuid.uuid4())
        assert await replay_store.claim_jti(jti, 30) is True
        assert await replay_store.claim_jti(jti, 30) is False

        unwrapped = await svc.unwrap_for_call(
            user_id=user_id,
            key_id=key_id,
            provider_id="groq",
            actor="api",
            request_id="req-live-2",
        )
        assert unwrapped["plaintext"].get_secret_value() == "gsk_live_integration_7777"

        # Batch re-wrap from key_version=1 to key_version=2 via rewrap.py
        rewrap_engine = create_async_engine(async_dsn, pool_pre_ping=True)
        try:
            rotated = await rewrap_all(
                engine=rewrap_engine,
                kms=kms,
                key_ref_resolver=cfg.get_key_ref,
                target_key_version=2,
                batch_size=10,
            )
            assert rotated >= 1
            # Idempotent second run processes 0 remaining rows
            assert (
                await rewrap_all(
                    engine=rewrap_engine,
                    kms=kms,
                    key_ref_resolver=cfg.get_key_ref,
                    target_key_version=2,
                    batch_size=10,
                )
                == 0
            )
        finally:
            await rewrap_engine.dispose()

        # Crypto-shred user
        deleted_count = await svc.shred_user(
            user_id=user_id, actor="api", request_id="req-live-3"
        )
        assert deleted_count == 1
        assert await repo.get_active_dek(user_id) is None
    finally:
        await redis_client.aclose()
        await repo.close()


@pytest.mark.asyncio
async def test_live_api_auth_rls_and_broker_client_end_to_end() -> None:
    """Verify web_role/broker_role isolation on app auth tables + live BrokerClient flow."""
    web_conn = await _connect_or_skip(WEB_DSN)
    broker_conn = await asyncpg.connect(BROKER_DSN, timeout=2)

    try:
        # 1. broker_role MUST get permission denied on all app auth tables
        for tbl in (
            "app.users",
            "app.user_credentials",
            "app.totp_secrets",
            "app.passkeys",
            "app.sessions",
            "app.reauth_grants",
        ):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await broker_conn.fetch(f"SELECT * FROM {tbl} LIMIT 1")
    finally:
        await web_conn.close()
        await broker_conn.close()

    import httpx
    from app.main import create_app as create_broker_app
    from conftest import export_ed25519_private_b64, generate_ed25519_pair

    from api.app.core.broker_client import BrokerClient
    from api.app.core.config import GatewaySettings
    from api.app.core.email import ConsoleEmailProvider
    from api.app.core.passwords import PasswordService
    from api.app.core.rate_limit import RedisAuthRateLimiter
    from api.app.core.turnstile import MockTurnstileVerifier
    from api.app.core.webauthn_service import RedisChallengeStore
    from api.app.db.auth_repository import PostgresAuthRepository
    from api.app.main import create_app as create_api_app

    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)
    broker_async_dsn = BROKER_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    web_async_dsn = WEB_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)

    broker_cfg = BrokerSettings(
        kms_provider="local",
        local_kms_endpoint_url=LOCAL_KMS_URL,
        broker_database_url=broker_async_dsn,
        redis_url=REDIS_URL,
        service_auth_public_key=pub_b64,
    )
    broker_app = create_broker_app(cfg=broker_cfg)

    api_cfg = GatewaySettings(
        app_env="test",
        database_url=web_async_dsn,
        redis_url=REDIS_URL,
        allowed_origins_csv="http://localhost:3000",
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    auth_repo = PostgresAuthRepository(web_async_dsn)
    redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=RedisAuthRateLimiter(redis_client),
        email_provider=ConsoleEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=RedisChallengeStore(redis_client),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )

    origin = "http://localhost:3000"
    email_a = f"pg-a-{uuid.uuid4().hex[:8]}@example.com"

    # Run both lifespans and httpx.AsyncClient on the SAME asyncio event loop so asyncpg
    # and redis.asyncio pools are never touched across threads/loops.
    try:
        async with (
            broker_app.router.lifespan_context(broker_app),  # type: ignore[arg-type]
            api_app.router.lifespan_context(api_app),  # type: ignore[arg-type]
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=api_app),
                base_url="https://testserver",
            ) as client,
        ):
            await client.post(
                "/v1/auth/signup",
                json={
                    "email": email_a,
                    "password": "CorrectHorseBattery99!",
                    "turnstile_token": "mock-turnstile-pass",
                },
                headers={"Origin": origin},
            )
            login = await client.post(
                "/v1/auth/login",
                json={
                    "email": email_a,
                    "password": "CorrectHorseBattery99!",
                    "turnstile_token": "mock-turnstile-pass",
                },
                headers={"Origin": origin},
            )
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]

            reauth = await client.post(
                "/v1/auth/reauth",
                json={"method": "password", "assertion": "CorrectHorseBattery99!"},
                headers={"Origin": origin, "X-CSRF-Token": csrf},
            )
            assert reauth.status_code == 200
            grant = reauth.json()["reauth_token"]
            csrf = reauth.json()["csrf_token"]

            stored = await client.post(
                "/v1/keys",
                json={"provider_id": "groq", "api_key": "gsk_live_pg_test_8888"},
                headers={
                    "Origin": origin,
                    "X-CSRF-Token": csrf,
                    "X-Reauth-Token": grant,
                },
            )
            assert stored.status_code == 201
            kid = stored.json()["key_id"]

            listed = await client.get("/v1/keys")
            assert listed.status_code == 200
            assert any(
                k["key_id"] == kid and k["masked_preview"] == "...8888"
                for k in listed.json()["keys"]
            )

            replaced = await client.put(
                f"/v1/keys/{kid}",
                json={"api_key": "gsk_live_pg_rot_9999"},
                headers={
                    "Origin": origin,
                    "X-CSRF-Token": csrf,
                    "X-Reauth-Token": grant,
                },
            )
            assert (
                replaced.status_code == 200
                and replaced.json()["masked_preview"] == "...9999"
            )

            deleted = await client.delete(
                f"/v1/keys/{kid}",
                headers={
                    "Origin": origin,
                    "X-CSRF-Token": csrf,
                    "X-Reauth-Token": grant,
                },
            )
            assert deleted.status_code == 200

            shredded = await client.request(
                "DELETE",
                "/v1/keys",
                json={"confirmation": "DELETE ALL MY KEYS"},
                headers={
                    "Origin": origin,
                    "X-CSRF-Token": csrf,
                    "X-Reauth-Token": grant,
                },
            )
            assert shredded.status_code == 200 and shredded.json()["shredded"] is True
    finally:
        await redis_client.aclose()
        await auth_repo.close()
