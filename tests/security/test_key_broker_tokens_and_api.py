"""Security tests for Key Broker service auth, lifecycle, rotation, shred, and anomaly detection."""

from __future__ import annotations

import time
import uuid

import pytest
from app.core.anomaly import (
    DecryptRateMonitor,
    InMemorySlidingWindowCounter,
    SecurityAlert,
)
from app.core.config import BrokerSettings
from app.core.crypto import decrypt_api_key
from app.core.secrets import SecretBytes
from app.core.service_auth import InMemoryReplayStore, sign_service_token
from app.db.repository import InMemoryVaultRepository
from app.main import create_app
from conftest import StubLocalKms, generate_ed25519_pair
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient


class _CapturingAlertSink:
    def __init__(self) -> None:
        self.alerts: list[SecurityAlert] = []

    async def emit(self, alert: SecurityAlert) -> None:
        self.alerts.append(alert)


def _build_test_broker(
    *,
    user_threshold: int = 30,
    global_threshold: int = 300,
    current_key_version: int = 1,
) -> tuple[
    TestClient,
    Ed25519PrivateKey,
    InMemoryVaultRepository,
    StubLocalKms,
    _CapturingAlertSink,
    BrokerSettings,
]:
    priv, pub_b64 = generate_ed25519_pair()
    cfg = BrokerSettings(
        service_auth_public_key=pub_b64,
        kms_current_key_version=current_key_version,
        decrypt_rate_user_threshold=user_threshold,
        decrypt_rate_global_threshold=global_threshold,
    )
    repo = InMemoryVaultRepository()
    kms = StubLocalKms()
    replay = InMemoryReplayStore()
    sink = _CapturingAlertSink()
    monitor = DecryptRateMonitor(
        counter=InMemorySlidingWindowCounter(),
        alert_sink=sink,
        window_seconds=60,
        user_threshold=user_threshold,
        global_threshold=global_threshold,
    )
    app = create_app(
        cfg=cfg, repo=repo, kms=kms, replay_store=replay, rate_monitor=monitor
    )
    return TestClient(app), priv, repo, kms, sink, cfg


def test_service_token_rejects_expired_wrong_aud_wrong_scope_bad_sig_and_replay() -> (
    None
):
    client, priv, _, _, _, _ = _build_test_broker()
    other_priv, _ = generate_ed25519_pair()
    user_id = str(uuid.uuid4())
    body = {
        "user_id": user_id,
        "provider_id": "groq",
        "plaintext": "gsk_test_value_12345",
    }

    with client:
        # 1. Missing Authorization header
        r = client.post("/internal/v1/keys/store", json=body)
        assert r.status_code == 401
        assert r.json() == {
            "error": {"code": "UNAUTHORIZED", "message": "Unauthorized"}
        }

        # 2. Expired token
        now = int(time.time())
        expired = sign_service_token(priv, scope="store", iat=now - 30, exp=now - 1)
        assert (
            client.post(
                "/internal/v1/keys/store",
                json=body,
                headers={"Authorization": f"Bearer {expired}"},
            ).status_code
            == 401
        )

        # 3. TTL > 60s rejected
        too_long = sign_service_token(priv, scope="store", ttl_seconds=61)
        assert (
            client.post(
                "/internal/v1/keys/store",
                json=body,
                headers={"Authorization": f"Bearer {too_long}"},
            ).status_code
            == 401
        )

        # 4. Wrong audience
        wrong_aud = sign_service_token(priv, scope="store", aud="other-service")
        assert (
            client.post(
                "/internal/v1/keys/store",
                json=body,
                headers={"Authorization": f"Bearer {wrong_aud}"},
            ).status_code
            == 401
        )

        # 5. Wrong scope
        wrong_scope = sign_service_token(priv, scope="unwrap")
        assert (
            client.post(
                "/internal/v1/keys/store",
                json=body,
                headers={"Authorization": f"Bearer {wrong_scope}"},
            ).status_code
            == 401
        )

        # 6. Bad signature (wrong Ed25519 key)
        bad_sig = sign_service_token(other_priv, scope="store")
        assert (
            client.post(
                "/internal/v1/keys/store",
                json=body,
                headers={"Authorization": f"Bearer {bad_sig}"},
            ).status_code
            == 401
        )

        # 7. Replayed jti rejected on second call
        reusable = sign_service_token(priv, scope="store", jti=str(uuid.uuid4()))
        first = client.post(
            "/internal/v1/keys/store",
            json=body,
            headers={"Authorization": f"Bearer {reusable}"},
        )
        assert first.status_code == 201
        second = client.post(
            "/internal/v1/keys/store",
            json=body,
            headers={"Authorization": f"Bearer {reusable}"},
        )
        assert second.status_code == 401
        assert second.json() == {
            "error": {"code": "UNAUTHORIZED", "message": "Unauthorized"}
        }


def test_store_replace_unwrap_provider_mismatch_and_delete() -> None:
    client, priv, repo, kms, _, _ = _build_test_broker()
    user_id = str(uuid.uuid4())

    with client:
        store_tok = sign_service_token(priv, scope="store")
        res = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": user_id,
                "provider_id": "groq",
                "plaintext": "gsk_initial_key_9876",
            },
            headers={"Authorization": f"Bearer {store_tok}"},
        )
        assert res.status_code == 201
        data = res.json()
        key_id = data["key_id"]
        assert data["masked_preview"] == "...9876"
        assert data["key_version"] == 1
        assert data["dek_version"] == 1

        # Provider mismatch must fail BEFORE calling KMS unwrap
        unwrap_calls_before = kms.unwrap_calls
        mismatch_tok = sign_service_token(priv, scope="unwrap")
        mismatch = client.post(
            "/internal/v1/keys/unwrap-for-call",
            json={"user_id": user_id, "key_id": key_id, "provider_id": "openai"},
            headers={"Authorization": f"Bearer {mismatch_tok}"},
        )
        assert mismatch.status_code == 403
        assert kms.unwrap_calls == unwrap_calls_before

        # Valid unwrap returns plaintext
        unwrap_tok = sign_service_token(priv, scope="unwrap")
        unwrapped = client.post(
            "/internal/v1/keys/unwrap-for-call",
            json={"user_id": user_id, "key_id": key_id, "provider_id": "groq"},
            headers={"Authorization": f"Bearer {unwrap_tok}"},
        )
        assert unwrapped.status_code == 200
        assert unwrapped.json()["plaintext"] == "gsk_initial_key_9876"

        # Replace updates ciphertext and metadata
        replace_tok = sign_service_token(priv, scope="replace")
        replaced = client.post(
            "/internal/v1/keys/replace",
            json={
                "user_id": user_id,
                "key_id": key_id,
                "plaintext": "gsk_rotated_key_4321",
            },
            headers={"Authorization": f"Bearer {replace_tok}"},
        )
        assert replaced.status_code == 200
        assert replaced.json()["masked_preview"] == "...4321"

        unwrap_tok2 = sign_service_token(priv, scope="unwrap")
        unwrapped2 = client.post(
            "/internal/v1/keys/unwrap-for-call",
            json={"user_id": user_id, "key_id": key_id, "provider_id": "groq"},
            headers={"Authorization": f"Bearer {unwrap_tok2}"},
        )
        assert unwrapped2.status_code == 200
        assert unwrapped2.json()["plaintext"] == "gsk_rotated_key_4321"

        # Delete removes vault_keys row and marks metadata deleted
        del_tok = sign_service_token(priv, scope="delete")
        deleted = client.post(
            "/internal/v1/keys/delete",
            json={"user_id": user_id, "key_id": key_id},
            headers={"Authorization": f"Bearer {del_tok}"},
        )
        assert deleted.status_code == 200
        assert repo.key_metadata[key_id].status == "deleted"
        assert key_id not in repo.vault_keys


def test_lazy_rotation_preserves_old_reads_and_upgrades_key_version() -> None:
    client, priv, repo, _, _, cfg = _build_test_broker(current_key_version=1)
    user_id = str(uuid.uuid4())

    with client:
        store_tok = sign_service_token(priv, scope="store")
        res = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": user_id,
                "provider_id": "groq",
                "plaintext": "gsk_v1_secret_1111",
            },
            headers={"Authorization": f"Bearer {store_tok}"},
        )
        assert res.status_code == 201
        key_id = res.json()["key_id"]
        assert repo.user_deks[user_id].key_version == 1

        # Rotate active KMS key version to 2 without downtime
        cfg.kms_current_key_version = 2

        unwrap_tok = sign_service_token(priv, scope="unwrap")
        unwrapped = client.post(
            "/internal/v1/keys/unwrap-for-call",
            json={"user_id": user_id, "key_id": key_id, "provider_id": "groq"},
            headers={"Authorization": f"Bearer {unwrap_tok}"},
        )
        assert unwrapped.status_code == 200
        assert unwrapped.json()["plaintext"] == "gsk_v1_secret_1111"
        assert unwrapped.json()["key_version"] == 2
        assert repo.user_deks[user_id].key_version == 2
        assert repo.vault_keys[key_id].key_version == 2


@pytest.mark.asyncio
async def test_crypto_shred_destroys_dek_and_renders_backup_ciphertext_undecryptable() -> (
    None
):
    client, priv, repo, kms, _, cfg = _build_test_broker()
    user_id = str(uuid.uuid4())

    with client:
        store_tok = sign_service_token(priv, scope="store")
        res = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": user_id,
                "provider_id": "groq",
                "plaintext": "gsk_before_shred_5555",
            },
            headers={"Authorization": f"Bearer {store_tok}"},
        )
        assert res.status_code == 201
        key_id = res.json()["key_id"]

        # Snapshot residual backup fixture BEFORE shredding
        backup_vk = repo.vault_keys[key_id]
        residual_ciphertext = bytes(backup_vk.ciphertext)
        residual_nonce = bytes(backup_vk.nonce)

        # Shred user atomically
        shred_tok = sign_service_token(priv, scope="shred")
        shred_res = client.post(
            f"/internal/v1/users/{user_id}/shred",
            headers={"Authorization": f"Bearer {shred_tok}"},
        )
        assert shred_res.status_code == 200
        assert shred_res.json()["shredded"] is True
        assert shred_res.json()["deleted_keys_count"] == 1

        # Verify DEK wiped, vault_keys emptied, metadata deleted, and shred audited
        assert repo.user_deks[user_id].wrapped_dek is None
        assert repo.user_deks[user_id].shredded_at is not None
        assert key_id not in repo.vault_keys
        assert repo.key_metadata[key_id].status == "deleted"
        assert any(a.event == "shred" and a.user_id == user_id for a in repo.audit_log)

        # Even if the user re-onboards later with a fresh DEK, old backup ciphertext CANNOT decrypt
        new_store_tok = sign_service_token(priv, scope="store")
        re_stored = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": user_id,
                "provider_id": "groq",
                "plaintext": "gsk_new_post_shred",
            },
            headers={"Authorization": f"Bearer {new_store_tok}"},
        )
        assert re_stored.status_code == 201
        assert re_stored.json()["dek_version"] == 2
        new_wrapped = repo.user_deks[user_id].wrapped_dek
        assert new_wrapped is not None
        new_dek = SecretBytes(await kms.unwrap(new_wrapped, cfg.get_key_ref(1)))
        with pytest.raises(InvalidTag):
            decrypt_api_key(
                new_dek,
                residual_ciphertext,
                residual_nonce,
                user_id=user_id,
                provider_id="groq",
                key_id=key_id,
            )


def test_decrypt_rate_anomaly_emits_user_and_global_alerts() -> None:
    client, priv, _, _, sink, _ = _build_test_broker(
        user_threshold=2, global_threshold=3
    )
    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())

    with client:
        res_a = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": user_a,
                "provider_id": "groq",
                "plaintext": "gsk_user_a_secret_123",
            },
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='store')}"
            },
        )
        res_b = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": user_b,
                "provider_id": "groq",
                "plaintext": "gsk_user_b_secret_456",
            },
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='store')}"
            },
        )
        kid_a = res_a.json()["key_id"]
        kid_b = res_b.json()["key_id"]

        # 3 unwraps for user_a exceeds user_threshold=2
        for _ in range(3):
            r = client.post(
                "/internal/v1/keys/unwrap-for-call",
                json={"user_id": user_a, "key_id": kid_a, "provider_id": "groq"},
                headers={
                    "Authorization": f"Bearer {sign_service_token(priv, scope='unwrap')}"
                },
            )
            assert r.status_code == 200

        assert any(
            a.alert_type == "decrypt_rate_user_spike" and a.user_id == user_a
            for a in sink.alerts
        )

        # 4th unwrap (user_b) exceeds global_threshold=3
        r_b = client.post(
            "/internal/v1/keys/unwrap-for-call",
            json={"user_id": user_b, "key_id": kid_b, "provider_id": "groq"},
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='unwrap')}"
            },
        )
        assert r_b.status_code == 200
        assert any(a.alert_type == "decrypt_rate_global_spike" for a in sink.alerts)
