"""Sprint 7 Part A security tests: GDPR Data Export (ZIP) & Full Account Crypto-Shred Deletion.

Covers:
  - POST /v1/account/export requires step-up re-auth (403 reauth_required otherwise)
  - Exported ZIP contains strictly the requesting user's profile.json, keys_metadata.json,
    conversations.json, documents.json, media_assets.json, virtual_keys.json, audit_log.json
  - Zero plaintext keys, DEKs, password hashes, or raw virtual key tokens in the ZIP
  - POST /v1/account/delete requires step-up re-auth + confirm_phrase == "DELETE MY ACCOUNT"
  - Destroys user's wrapped DEK & vault keys in key-broker/ FIRST, purges R2 objects,
    deletes chat/RAG/media/virtual-key/user rows, invalidates sessions, clears cookies,
    emits zero-PII crypto_shred_account audit log, and fails closed on subsequent unwrap_for_call
  - OpenAPI 3.1 validation passes
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import logging
import sys
import uuid
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from app.core.anomaly import (
    DecryptRateMonitor,
    InMemorySlidingWindowCounter,
    LoggingAlertSink,
)
from app.core.config import BrokerSettings
from app.core.service_auth import InMemoryReplayStore
from app.db.repository import InMemoryVaultRepository
from app.main import create_app as create_broker_app
from conftest import StubLocalKms, export_ed25519_private_b64, generate_ed25519_pair
from fastapi.testclient import TestClient
from openapi_spec_validator import validate as validate_openapi

from api.app.auth.virtual_keys import InMemoryVirtualKeyRateLimiter
from api.app.core.broker_client import BrokerClient, BrokerClientError
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.db.chat_repository import InMemoryChatRepository
from api.app.db.media_repository import InMemoryMediaRepository
from api.app.db.rag_repository import InMemoryRagRepository, RagChunkInput
from api.app.db.virtual_keys_repository import InMemoryVirtualKeysRepository
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from api.app.storage.r2_client import InMemoryR2StorageClient
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
GROQ_FIXTURE_VAL = "test-groq-aaaa-aaaa-0001"
GOOGLE_FIXTURE_VAL = "test-google-aaaa-aaaa-0002"


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s7_gdpr"
    cached = sys.modules.get(mod_name)
    if cached is not None:
        return cached
    target = REPO_ROOT / "mock-server" / "app" / "main.py"
    spec = importlib.util.spec_from_file_location(mod_name, target)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = module
    spec.loader.exec_module(module)
    return module


@contextmanager
def _gdpr_stack() -> Iterator[dict[str, Any]]:
    mock_srv = _load_mock_server()
    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    auth_repo = InMemoryAuthRepository(metadata_source=vault_repo)
    chat_repo = InMemoryChatRepository()
    media_repo = InMemoryMediaRepository()
    rag_repo = InMemoryRagRepository()
    vk_repo = InMemoryVirtualKeysRepository()
    r2_storage = InMemoryR2StorageClient()

    broker_app = create_broker_app(
        cfg=BrokerSettings(service_auth_public_key=pub_b64),
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=500,
            global_threshold=1000,
        ),
    )
    broker_client = BrokerClient(
        base_url="http://key-broker.test",
        private_key_b64=priv_b64,
        transport=httpx.ASGITransport(app=broker_app),
    )

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        chat_repo=chat_repo,
        media_repo=media_repo,
        rag_repo=rag_repo,
        virtual_keys_repo=vk_repo,
        virtual_key_rate_limiter=InMemoryVirtualKeyRateLimiter(),
        r2_storage=r2_storage,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(
            window_seconds=60,
            ip_max=200,
            account_max=100,
            lockout_threshold=9999,
            lockout_base_seconds=1,
        ),
        email_provider=_MemoryEmailProvider(),
        broker_client=broker_client,
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=httpx.ASGITransport(app=mock_srv.app),
    )

    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        yield {
            "client_a": client_a,
            "client_b": client_b,
            "vault_repo": vault_repo,
            "auth_repo": auth_repo,
            "chat_repo": chat_repo,
            "media_repo": media_repo,
            "rag_repo": rag_repo,
            "vk_repo": vk_repo,
            "r2_storage": r2_storage,
            "broker_client": broker_client,
        }


def _signup_login_reauth(client: TestClient, email: str) -> tuple[str, str, str]:
    pwd = "CorrectHorseBattery99!"
    client.post(
        "/v1/auth/signup",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    login = client.post(
        "/v1/auth/login",
        json={
            "email": email,
            "password": pwd,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert login.status_code == 200, login.text
    login_data = login.json()
    csrf = str(login_data["csrf_token"])
    user_id = str(login_data["user_id"])

    reauth = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": pwd},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth.status_code == 200, reauth.text
    reauth_data = reauth.json()
    return user_id, str(reauth_data["csrf_token"]), str(reauth_data["reauth_token"])


def test_gdpr_export_requires_reauth_is_tenant_scoped_and_zero_secret() -> None:
    """Verify GDPR ZIP export enforces step-up re-auth, tenant scope, and zero key leaks."""
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate_openapi(spec)
    assert "/v1/account/export" in spec["paths"]
    assert "/v1/account/delete" in spec["paths"]

    with _gdpr_stack() as ctx:
        client_a: TestClient = ctx["client_a"]
        client_b: TestClient = ctx["client_b"]
        user_a, csrf_a, reauth_a = _signup_login_reauth(
            client_a, "gdpr-alice@example.com"
        )
        user_b, csrf_b, reauth_b = _signup_login_reauth(
            client_b, "gdpr-bob@example.com"
        )

        # Seed User A keys, virtual key, chat folder/thread/message, R2 media & RAG doc
        key_a = client_a.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": GROQ_FIXTURE_VAL},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert key_a.status_code == 201

        vk_res = client_a.post(
            "/v1/virtual-keys",
            json={"name": "Alice CLI Key"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert vk_res.status_code == 201
        raw_vk_token = vk_res.json()["token"]

        # Seed User B data to verify zero cross-tenant leakage into Alice's export
        client_b.post(
            "/v1/keys",
            json={"provider_id": "google-ai-studio", "api_key": GOOGLE_FIXTURE_VAL},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b,
                "X-Reauth-Token": reauth_b,
            },
        )

        async def _seed_tenant_records() -> None:
            folder_a = await ctx["chat_repo"].create_folder(
                user_id=user_a, name="Alice Folder"
            )
            thread_a = await ctx["chat_repo"].create_thread(
                user_id=user_a,
                title="Alice Private Chat",
                folder_id=folder_a.folder_id,
            )
            await ctx["chat_repo"].create_message(
                user_id=user_a,
                thread_id=thread_a.thread_id,
                role="user",
                content="Alice confidential prompt",
            )
            thread_b = await ctx["chat_repo"].create_thread(
                user_id=user_b,
                title="Bob Secret Thread",
            )
            await ctx["chat_repo"].create_message(
                user_id=user_b,
                thread_id=thread_b.thread_id,
                role="user",
                content="Bob secret message 8899",
            )
            asset_a_id = str(uuid.uuid4())
            obj_key_a = await ctx["r2_storage"].put_private_user_object(
                user_id=user_a,
                asset_id=asset_a_id,
                filename="alice.txt",
                data=b"alice document body",
                content_type="text/plain",
            )
            await ctx["media_repo"].create_asset(
                asset_id=asset_a_id,
                user_id=user_a,
                studio_type="upload",
                direction="uploaded",
                object_key=obj_key_a,
                original_filename="alice.txt",
                mime_type="text/plain",
                byte_size=19,
                sha256_hex="a" * 64,
                scan_status="clean",
            )
            await ctx["rag_repo"].create_document_with_chunks(
                document_id=str(uuid.uuid4()),
                user_id=user_a,
                asset_id=asset_a_id,
                thread_id=thread_a.thread_id,
                title="Alice Research Paper",
                mime_type="text/plain",
                page_count=1,
                embedding_provider="google-ai-studio",
                embedding_model="gemini-embedding-001",
                chunks=[
                    RagChunkInput(
                        chunk_index=0,
                        page_number=1,
                        section_heading="Intro",
                        content="Alice chunk content",
                        token_estimate=5,
                        embedding=[1.0] + [0.0] * 767,
                    )
                ],
            )

        asyncio.run(_seed_tenant_records())

        # 1. Missing step-up re-auth MUST fail with 403 reauth_required
        no_reauth = client_a.post(
            "/v1/account/export",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert no_reauth.status_code == 403
        assert no_reauth.json()["error"]["code"] == "reauth_required"

        # 2. Valid step-up re-auth returns valid ZIP archive
        exp_res = client_a.post(
            "/v1/account/export",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert exp_res.status_code == 200, exp_res.text
        assert exp_res.headers["content-type"].startswith("application/zip")
        assert (
            'filename="velqora-gdpr-export.zip"'
            in exp_res.headers["content-disposition"]
        )

        with zipfile.ZipFile(io.BytesIO(exp_res.content), "r") as zf:
            names = set(zf.namelist())
            assert names == {
                "profile.json",
                "keys_metadata.json",
                "conversations.json",
                "documents.json",
                "media_assets.json",
                "virtual_keys.json",
                "audit_log.json",
            }
            all_text = "\n".join(zf.read(name).decode("utf-8") for name in names)

            profile = json.loads(zf.read("profile.json"))
            assert profile["user_id"] == user_a
            assert profile["email"] == "gdpr-alice@example.com"
            assert "password_hash" not in profile

            keys_meta = json.loads(zf.read("keys_metadata.json"))
            assert len(keys_meta) == 1
            assert keys_meta[0]["provider_id"] == "groq"

            convos = json.loads(zf.read("conversations.json"))
            assert len(convos["folders"]) == 1
            assert len(convos["threads"]) == 1
            assert convos["threads"][0]["title"] == "Alice Private Chat"

            docs = json.loads(zf.read("documents.json"))
            assert len(docs) == 1
            assert docs[0]["title"] == "Alice Research Paper"

            media = json.loads(zf.read("media_assets.json"))
            assert len(media) == 1
            assert media[0]["original_filename"] == "alice.txt"

            vkeys = json.loads(zf.read("virtual_keys.json"))
            assert len(vkeys) == 1
            assert vkeys[0]["key_prefix"] == raw_vk_token[:10]
            assert "sha256_hash" not in vkeys[0]

            audit = json.loads(zf.read("audit_log.json"))
            assert any(ev["event"] == "add" for ev in audit)

            # Zero plaintext secrets, DEKs, raw virtual keys, password hashes, or Bob's data
            assert GROQ_FIXTURE_VAL not in all_text
            assert GOOGLE_FIXTURE_VAL not in all_text
            assert raw_vk_token not in all_text
            assert "CorrectHorseBattery99!" not in all_text
            assert "Bob Secret Thread" not in all_text
            assert "Bob secret message 8899" not in all_text
            assert "gdpr-bob@example.com" not in all_text


def test_account_delete_crypto_shred_purges_all_zones_and_blocks_unwrap(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify full account deletion crypto-shreds DEK, purges R2/DB/sessions, and fails closed."""
    caplog.set_level(logging.INFO)
    with _gdpr_stack() as ctx:
        client_a: TestClient = ctx["client_a"]
        user_a, csrf_a, reauth_a = _signup_login_reauth(
            client_a, "shred-alice@example.com"
        )

        add_res = client_a.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": GROQ_FIXTURE_VAL},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert add_res.status_code == 201
        key_id = str(add_res.json()["key_id"])

        vk_res = client_a.post(
            "/v1/virtual-keys",
            json={"name": "Disposable Key"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert vk_res.status_code == 201
        raw_vk = vk_res.json()["token"]

        async def _seed_user_state() -> tuple[str, str]:
            thr = await ctx["chat_repo"].create_thread(
                user_id=user_a, title="Shred Chat"
            )
            await ctx["chat_repo"].create_message(
                user_id=user_a, thread_id=thr.thread_id, role="user", content="Bye"
            )
            aid_clean = str(uuid.uuid4())
            aid_quar = str(uuid.uuid4())
            k1 = await ctx["r2_storage"].put_private_user_object(
                user_id=user_a,
                asset_id=aid_clean,
                filename="file.txt",
                data=b"private",
                content_type="text/plain",
            )
            k2 = await ctx["r2_storage"].put_quarantine_object(
                user_id=user_a,
                asset_id=aid_quar,
                filename="pending.txt",
                data=b"quarantine",
                content_type="text/plain",
            )
            await ctx["media_repo"].create_asset(
                asset_id=aid_clean,
                user_id=user_a,
                studio_type="upload",
                direction="uploaded",
                object_key=k1,
                original_filename="file.txt",
                mime_type="text/plain",
                byte_size=7,
                sha256_hex="c" * 64,
                scan_status="clean",
            )
            await ctx["rag_repo"].create_document_with_chunks(
                document_id=str(uuid.uuid4()),
                user_id=user_a,
                asset_id=aid_clean,
                thread_id=None,
                title="Shred Doc",
                mime_type="text/plain",
                page_count=1,
                embedding_provider="google-ai-studio",
                embedding_model="gemini-embedding-001",
                chunks=[
                    RagChunkInput(
                        chunk_index=0,
                        page_number=1,
                        section_heading=None,
                        content="chunk",
                        token_estimate=1,
                        embedding=[1.0] + [0.0] * 767,
                    )
                ],
            )
            return k1, k2

        clean_key, quar_key = asyncio.run(_seed_user_state())

        # 1. Missing step-up re-auth -> 403 reauth_required
        no_reauth = client_a.post(
            "/v1/account/delete",
            json={"confirm_phrase": "DELETE MY ACCOUNT"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert no_reauth.status_code == 403
        assert no_reauth.json()["error"]["code"] == "reauth_required"

        # 2. Wrong confirmation phrase -> 400
        bad_phrase = client_a.post(
            "/v1/account/delete",
            json={"confirm_phrase": "delete"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert bad_phrase.status_code == 400

        # 3. Valid deletion executes crypto-shred + R2 purge + DB cascade + session revocation
        del_res = client_a.post(
            "/v1/account/delete",
            json={"confirm_phrase": "DELETE MY ACCOUNT"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert del_res.status_code == 200, del_res.text
        body = del_res.json()
        assert body["deleted"] is True
        assert body["shredded_keys_count"] == 1
        assert body["purged_r2_objects"] == 2
        assert body["revoked_sessions"] >= 1
        assert body["audit_event"] == "crypto_shred_account"

        # 4. Verify DEK is destroyed, R2 objects are gone, DB rows are gone, session & VK fail
        dek_row = ctx["vault_repo"].user_deks.get(user_a)
        assert dek_row is not None
        assert dek_row.wrapped_dek is None
        assert dek_row.shredded_at is not None

        assert not ctx["r2_storage"].object_exists(clean_key)
        assert not ctx["r2_storage"].object_exists(quar_key)
        assert asyncio.run(ctx["chat_repo"].list_threads(user_id=user_a))[0] == []
        assert asyncio.run(ctx["rag_repo"].list_documents(user_id=user_a)) == []
        assert asyncio.run(ctx["vk_repo"].list_virtual_keys(user_a)) == []
        assert asyncio.run(ctx["auth_repo"].get_user_by_id(user_a)) is None

        # Subsequent unwrap_for_call MUST fail closed (404)
        with pytest.raises(BrokerClientError) as exc_info:
            asyncio.run(
                ctx["broker_client"].unwrap_for_call(
                    user_id=user_a,
                    key_id=key_id,
                    provider_id="groq",
                    request_id="req-post-shred",
                )
            )
        assert exc_info.value.status_code in {404, 410}

        # Existing session & virtual key are rejected
        assert client_a.get("/v1/virtual-keys").status_code == 401
        with TestClient(client_a.app, base_url="https://testserver") as ext_client:
            assert (
                ext_client.get(
                    "/v1/models",
                    headers={"Authorization": f"Bearer {raw_vk}"},
                ).status_code
                == 401
            )

        # Immutable audit event logged with zero PII or plaintext key
        captured = capsys.readouterr()
        logs = (
            "\n".join(rec.getMessage() for rec in caplog.records) + "\n" + captured.err
        )
        assert "event=crypto_shred_account" in logs
        assert "shred-alice@example.com" not in logs
        assert GROQ_FIXTURE_VAL not in logs
