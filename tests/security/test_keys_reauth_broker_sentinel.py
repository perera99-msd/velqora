"""Re-auth enforcement, real BrokerClient -> Key Broker lifecycle, and Sentinel tests."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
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

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService, hash_token
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.main import create_app as create_api_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

SENTINEL = "gsk_SENTINEL_API_NEVER_LEAK_9988776655"


@contextmanager
def _make_integrated_stack() -> Iterator[
    tuple[
        TestClient,
        InMemoryAuthRepository,
        InMemoryVaultRepository,
        _MemoryEmailProvider,
        GatewaySettings,
    ]
]:
    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    broker_cfg = BrokerSettings(service_auth_public_key=pub_b64)
    broker_app = create_broker_app(
        cfg=broker_cfg,
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=100,
            global_threshold=500,
        ),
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
    auth_repo = InMemoryAuthRepository(metadata_source=vault_repo)
    email = _MemoryEmailProvider()
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=email,
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        yield client, auth_repo, vault_repo, email, api_cfg


def _signup_and_login(client: TestClient, email_addr: str) -> str:
    client.post(
        "/v1/auth/signup",
        json={
            "email": email_addr,
            "password": "CorrectHorseBattery99!",
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    res = client.post(
        "/v1/auth/login",
        json={
            "email": email_addr,
            "password": "CorrectHorseBattery99!",
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert res.status_code == 200
    return str(res.json()["csrf_token"])


def test_reauth_enforcement_and_full_broker_client_lifecycle() -> None:
    with _make_integrated_stack() as (client, auth_repo, vault_repo, email, cfg):
        csrf_a = _signup_and_login(client, "vault-user@example.com")

        # 1. Key mutations without X-Reauth-Token MUST return 403
        assert (
            client.post(
                "/v1/keys",
                json={"provider_id": "groq", "api_key": "gsk_real_user_key_1111"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )
        fake_kid = str(uuid.uuid4())
        assert (
            client.put(
                f"/v1/keys/{fake_kid}",
                json={"api_key": "gsk_real_user_key_2222"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )
        assert (
            client.delete(
                f"/v1/keys/{fake_kid}",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )
        assert (
            client.request(
                "DELETE",
                "/v1/keys",
                json={"confirmation": "DELETE ALL MY KEYS"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
            ).status_code
            == 403
        )

        # 2. Obtain fresh re-auth grant (rotates session + sets new CSRF)
        reauth = client.post(
            "/v1/auth/reauth",
            json={"method": "password", "assertion": "CorrectHorseBattery99!"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert reauth.status_code == 200
        grant_token = reauth.json()["reauth_token"]
        csrf_a = reauth.json()["csrf_token"]
        sess_a_cookie = reauth.cookies.get(cfg.session_cookie_name)
        assert sess_a_cookie is not None

        # 3. Store key -> returns masked metadata ONLY (zero plaintext), alerts email
        created = client.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": "gsk_real_user_key_1111"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": grant_token,
            },
        )
        assert created.status_code == 201
        created_json = created.json()
        key_id = created_json["key_id"]
        assert created_json["masked_preview"] == "...1111"
        assert "gsk_real_user_key_1111" not in created.text
        assert key_id in vault_repo.vault_keys

        # 4. List keys reads metadata only
        listed = client.get("/v1/keys")
        assert listed.status_code == 200
        assert len(listed.json()["keys"]) == 1
        assert listed.json()["keys"][0]["masked_preview"] == "...1111"

        # 5. Replace key via BrokerClient -> real key-broker
        replaced = client.put(
            f"/v1/keys/{key_id}",
            json={"api_key": "gsk_rotated_user_key_2222"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": grant_token,
            },
        )
        assert replaced.status_code == 200
        assert replaced.json()["masked_preview"] == "...2222"
        assert "gsk_rotated_user_key_2222" not in replaced.text

        # 6. Cross-session grant rejection: new login (Session B) cannot reuse Session A's grant
        login_b = client.post(
            "/v1/auth/login",
            json={
                "email": "vault-user@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert login_b.status_code == 200
        csrf_b = str(login_b.json()["csrf_token"])
        cross_sess = client.delete(
            f"/v1/keys/{key_id}",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b,
                "X-Reauth-Token": grant_token,
            },
        )
        assert cross_sess.status_code == 403

        # Re-auth on Session B, verify expired grant rejected, then refresh and delete/shred
        reauth_b = client.post(
            "/v1/auth/reauth",
            json={"method": "password", "assertion": "CorrectHorseBattery99!"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        grant_b = reauth_b.json()["reauth_token"]
        csrf_b = reauth_b.json()["csrf_token"]

        # Expire grant_b in repository -> rejected with 403
        auth_repo.reauth_grants[hash_token(grant_b)].expires_at = datetime.now(
            UTC
        ) - timedelta(seconds=1)
        expired_res = client.delete(
            f"/v1/keys/{key_id}",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b,
                "X-Reauth-Token": grant_b,
            },
        )
        assert expired_res.status_code == 403

        # Obtain fresh grant -> delete single key -> store another -> shred-all requires typed phrase
        reauth_b2 = client.post(
            "/v1/auth/reauth",
            json={"method": "password", "assertion": "CorrectHorseBattery99!"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        grant_b2 = reauth_b2.json()["reauth_token"]
        csrf_b2 = reauth_b2.json()["csrf_token"]

        deleted = client.delete(
            f"/v1/keys/{key_id}",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b2,
                "X-Reauth-Token": grant_b2,
            },
        )
        assert deleted.status_code == 200 and deleted.json()["deleted"] is True

        client.post(
            "/v1/keys",
            json={"provider_id": "openai", "api_key": "sk_another_user_key_3333"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b2,
                "X-Reauth-Token": grant_b2,
            },
        )

        bad_phrase = client.request(
            "DELETE",
            "/v1/keys",
            json={"confirmation": "delete"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b2,
                "X-Reauth-Token": grant_b2,
            },
        )
        assert bad_phrase.status_code == 422

        shredded = client.request(
            "DELETE",
            "/v1/keys",
            json={"confirmation": "DELETE ALL MY KEYS"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b2,
                "X-Reauth-Token": grant_b2,
            },
        )
        assert shredded.status_code == 200
        assert shredded.json()["shredded"] is True
        assert shredded.json()["deleted_keys_count"] == 1
        assert len(client.get("/v1/keys").json()["keys"]) == 0

        # Email alerts fired for store/replace/delete/shred with ZERO plaintext keys
        for msg in email.sent:
            assert "gsk_real_user_key_1111" not in msg.body
            assert "gsk_rotated_user_key_2222" not in msg.body
            assert "sk_another_user_key_3333" not in msg.body


def test_api_key_routes_sentinel_secret_never_leaks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    responses: list[str] = []

    with _make_integrated_stack() as (client, _, _, email, _):
        # 401 unauthenticated with sentinel
        r401 = client.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": SENTINEL},
            headers={"Origin": ORIGIN},
        )
        responses.append(r401.text)

        csrf = _signup_and_login(client, "sentinel-api@example.com")

        # 403 missing re-auth with sentinel
        r403 = client.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": SENTINEL},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert r403.status_code == 403
        responses.append(r403.text)

        reauth = client.post(
            "/v1/auth/reauth",
            json={"method": "password", "assertion": "CorrectHorseBattery99!"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        grant = reauth.json()["reauth_token"]
        csrf = reauth.json()["csrf_token"]

        # 422 validation error (empty provider_id) alongside sentinel api_key
        r422 = client.post(
            "/v1/keys",
            json={"provider_id": "", "api_key": SENTINEL},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Reauth-Token": grant},
        )
        assert r422.status_code == 422
        responses.append(r422.text)

        # 201 store sentinel
        r201 = client.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": SENTINEL},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Reauth-Token": grant},
        )
        assert r201.status_code == 201
        responses.append(r201.text)
        responses.append(client.get("/v1/keys").text)

    for text_body in responses:
        assert SENTINEL not in text_body
        assert "gsk_SENTINEL" not in text_body

    for mail in email.sent:
        assert SENTINEL not in mail.body
        assert "gsk_SENTINEL" not in mail.body

    from api.app.core.logging import RedactingJsonFormatter

    fmt = RedactingJsonFormatter()
    for record in caplog.records:
        line = fmt.format(record)
        assert SENTINEL not in line
        assert "gsk_SENTINEL" not in line
