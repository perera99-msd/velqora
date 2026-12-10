"""Sprint 7 Part A security tests: Admin Suspension & Key-Broker Emergency Kill Switch.

Covers:
  - Strict RBAC: non-admin users receive 403 on all /v1/admin/* endpoints
  - Admin suspending a user immediately blocks both active sessions and uah_... virtual keys
    with 403 account_suspended; unsuspending restores access cleanly
  - Admin toggling Key-Broker kill switch (global or per-provider) immediately blocks
    unwrap_for_call in key-broker/ (503 kill_switch_active), skips kill-switched providers
    in AutoRouter, logs an audit event, and contains zero leaked secrets
"""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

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

from api.app.auth.virtual_keys import InMemoryVirtualKeyRateLimiter
from api.app.core.broker_client import BrokerClient, BrokerClientError
from api.app.core.config import GatewaySettings
from api.app.core.kill_switch import InMemoryKillSwitchStore
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.db.virtual_keys_repository import InMemoryVirtualKeysRepository
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
GROQ_FIXTURE_VAL = "test-groq-bbbb-bbbb-0001"
GOOGLE_FIXTURE_VAL = "test-google-bbbb-bbbb-0002"


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s7_admin"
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
def _admin_stack() -> Iterator[dict[str, Any]]:
    mock_srv = _load_mock_server()
    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    auth_repo = InMemoryAuthRepository(metadata_source=vault_repo)
    vk_repo = InMemoryVirtualKeysRepository()
    ks_store = InMemoryKillSwitchStore()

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
        ops_admin_emails_csv="ops-admin@example.com",
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        virtual_keys_repo=vk_repo,
        virtual_key_rate_limiter=InMemoryVirtualKeyRateLimiter(),
        kill_switch_store=ks_store,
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
        TestClient(api_app, base_url="https://testserver") as admin_client,
        TestClient(api_app, base_url="https://testserver") as user_client,
    ):
        yield {
            "admin_client": admin_client,
            "user_client": user_client,
            "broker_client": broker_client,
            "auth_repo": auth_repo,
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
    data = login.json()
    csrf = str(data["csrf_token"])
    uid = str(data["user_id"])

    reauth = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": pwd},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth.status_code == 200, reauth.text
    rdata = reauth.json()
    return uid, str(rdata["csrf_token"]), str(rdata["reauth_token"])


def test_admin_rbac_and_account_suspension_blocks_session_and_virtual_keys(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify non-admin 403 RBAC and immediate 403 account_suspended on session & virtual keys."""
    caplog.set_level(logging.INFO)
    with _admin_stack() as ctx:
        admin_client: TestClient = ctx["admin_client"]
        user_client: TestClient = ctx["user_client"]

        _admin_uid, admin_csrf, _admin_reauth = _signup_login_reauth(
            admin_client, "ops-admin@example.com"
        )
        user_uid, user_csrf, user_reauth = _signup_login_reauth(
            user_client, "standard-user@example.com"
        )

        # Connect 2 Tier 1 keys + mint virtual key for standard user
        for pid, secret in (
            ("groq", GROQ_FIXTURE_VAL),
            ("google-ai-studio", GOOGLE_FIXTURE_VAL),
        ):
            res_k = user_client.post(
                "/v1/keys",
                json={"provider_id": pid, "api_key": secret},
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": user_csrf,
                    "X-Reauth-Token": user_reauth,
                },
            )
            assert res_k.status_code == 201

        vk_res = user_client.post(
            "/v1/virtual-keys",
            json={"name": "User Dev Key"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": user_csrf,
                "X-Reauth-Token": user_reauth,
            },
        )
        assert vk_res.status_code == 201
        raw_vk = vk_res.json()["token"]

        # 1. Non-admin MUST receive 403 on all /v1/admin/* endpoints
        assert user_client.get("/v1/admin/kill-switch").status_code == 403
        assert (
            user_client.post(
                "/v1/admin/kill-switch",
                json={
                    "global_decrypt_disabled": True,
                    "disabled_providers": [],
                    "reason": "unauthorized",
                },
                headers={"Origin": ORIGIN, "X-CSRF-Token": user_csrf},
            ).status_code
            == 403
        )
        assert (
            user_client.post(
                f"/v1/admin/users/{user_uid}/suspend",
                json={"reason": "unauthorized"},
                headers={"Origin": ORIGIN, "X-CSRF-Token": user_csrf},
            ).status_code
            == 403
        )

        # 2. Admin suspends standard user
        susp_res = admin_client.post(
            f"/v1/admin/users/{user_uid}/suspend",
            json={"reason": "Abusive automated scraping"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": admin_csrf},
        )
        assert susp_res.status_code == 200, susp_res.text
        assert susp_res.json()["suspended"] is True
        assert susp_res.json()["is_active"] is False

        # Virtual key immediately receives 403 account_suspended
        with TestClient(user_client.app, base_url="https://testserver") as ext_client:
            vk_blocked = ext_client.post(
                "/v1/chat/completions",
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
                headers={"Authorization": f"Bearer {raw_vk}"},
            )
            assert vk_blocked.status_code == 403, vk_blocked.text
            assert vk_blocked.json()["error"]["code"] == "account_suspended"

        # If a session is not yet revoked (e.g. direct flag flip), session also gets 403 account_suspended
        # And revoked session gets 401; re-test with active session while is_active=False:
        assert user_client.get("/v1/virtual-keys").status_code in {401, 403}

        # 3. Admin unsuspends user -> virtual key works again immediately
        unsusp_res = admin_client.post(
            f"/v1/admin/users/{user_uid}/unsuspend",
            json={"reason": "Appeal approved"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": admin_csrf},
        )
        assert unsusp_res.status_code == 200, unsusp_res.text
        assert unsusp_res.json()["suspended"] is False
        assert unsusp_res.json()["is_active"] is True

        with TestClient(user_client.app, base_url="https://testserver") as ext_client:
            vk_restored = ext_client.get(
                "/v1/models",
                headers={"Authorization": f"Bearer {raw_vk}"},
            )
            assert vk_restored.status_code == 200

        # Also verify direct session check returns 403 account_suspended when is_active is False
        # while session is still live
        user_obj = asyncio.run(ctx["auth_repo"].get_user_by_id(user_uid))
        assert user_obj is not None
        # Re-login user to obtain a fresh live session, then flip is_active=False without revoking
        user_client.cookies.clear()
        relogin = user_client.post(
            "/v1/auth/login",
            json={
                "email": "standard-user@example.com",
                "password": "CorrectHorseBattery99!",
                "turnstile_token": "mock-turnstile-pass",
            },
            headers={"Origin": ORIGIN},
        )
        assert relogin.status_code == 200
        asyncio.run(ctx["auth_repo"].set_user_active(user_id=user_uid, is_active=False))
        sess_blocked = user_client.get("/v1/virtual-keys")
        assert sess_blocked.status_code == 403
        assert sess_blocked.json()["error"]["code"] == "account_suspended"


def test_key_broker_emergency_kill_switch_global_and_per_provider(
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify per-provider & global kill switch blocks unwrap_for_call (503) and routes around."""
    caplog.set_level(logging.INFO)
    with _admin_stack() as ctx:
        admin_client: TestClient = ctx["admin_client"]
        user_client: TestClient = ctx["user_client"]
        broker_client: BrokerClient = ctx["broker_client"]

        _admin_uid, admin_csrf, _admin_reauth = _signup_login_reauth(
            admin_client, "ops-admin@example.com"
        )
        user_uid, user_csrf, user_reauth = _signup_login_reauth(
            user_client, "ks-user@example.com"
        )

        k_groq = user_client.post(
            "/v1/keys",
            json={"provider_id": "groq", "api_key": GROQ_FIXTURE_VAL},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": user_csrf,
                "X-Reauth-Token": user_reauth,
            },
        )
        assert k_groq.status_code == 201
        groq_key_id = str(k_groq.json()["key_id"])

        k_google = user_client.post(
            "/v1/keys",
            json={"provider_id": "google-ai-studio", "api_key": GOOGLE_FIXTURE_VAL},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": user_csrf,
                "X-Reauth-Token": user_reauth,
            },
        )
        assert k_google.status_code == 201
        google_key_id = str(k_google.json()["key_id"])

        # Initial kill-switch state is inactive
        init_ks = admin_client.get("/v1/admin/kill-switch")
        assert init_ks.status_code == 200
        assert init_ks.json()["global_decrypt_disabled"] is False
        assert init_ks.json()["disabled_providers"] == []

        # 1. Per-provider kill switch on "groq":
        #    - key-broker blocks unwrap_for_call for groq (503 kill_switch_active)
        #    - google-ai-studio still unwraps and AutoRouter routes cleanly to google-ai-studio
        ks_prov = admin_client.post(
            "/v1/admin/kill-switch",
            json={
                "global_decrypt_disabled": False,
                "disabled_providers": ["groq"],
                "reason": "Groq incident response",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": admin_csrf},
        )
        assert ks_prov.status_code == 200, ks_prov.text
        assert ks_prov.json()["disabled_providers"] == ["groq"]

        with pytest.raises(BrokerClientError) as exc_groq:
            asyncio.run(
                broker_client.unwrap_for_call(
                    user_id=user_uid,
                    key_id=groq_key_id,
                    provider_id="groq",
                    request_id="req-ks-groq",
                )
            )
        assert exc_groq.value.status_code == 503
        assert exc_groq.value.code == "kill_switch_active"

        # Auto Mode routes around kill-switched groq to google-ai-studio!
        chat_ok = user_client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "Route around groq"}],
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": user_csrf},
        )
        assert chat_ok.status_code == 200, chat_ok.text
        assert chat_ok.json()["velqora_meta"]["provider_id"] == "google-ai-studio"

        # 2. Global kill switch blocks ALL unwrap_for_call operations in key-broker (503)
        ks_global = admin_client.post(
            "/v1/admin/kill-switch",
            json={
                "global_decrypt_disabled": True,
                "disabled_providers": [],
                "reason": "Emergency global vault halt",
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": admin_csrf},
        )
        assert ks_global.status_code == 200
        assert ks_global.json()["global_decrypt_disabled"] is True

        with pytest.raises(BrokerClientError) as exc_google:
            asyncio.run(
                broker_client.unwrap_for_call(
                    user_id=user_uid,
                    key_id=google_key_id,
                    provider_id="google-ai-studio",
                    request_id="req-ks-global",
                )
            )
        assert exc_google.value.status_code == 503
        assert exc_google.value.code == "kill_switch_active"

        # Verify audit log recorded and zero secrets leaked
        captured = capsys.readouterr()
        logs = (
            "\n".join(rec.getMessage() for rec in caplog.records) + "\n" + captured.err
        )
        assert "action=kill_switch_update" in logs
        assert "event=kill_switch_update" in logs
        assert GROQ_FIXTURE_VAL not in logs
        assert GOOGLE_FIXTURE_VAL not in logs
