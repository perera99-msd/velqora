"""Tests for POST /v1/keys/{key_id}/test, ProviderTester, rate limits, and audit trail."""

from __future__ import annotations

import importlib.util
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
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
from api.app.core.passwords import PasswordService
from api.app.core.provider_tester import HttpProviderTester, ProviderTester
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.main import create_app as create_api_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_mock_server_app() -> Any:
    mod_name = "velqora_mock_server_app_for_key_test"
    if mod_name in sys.modules:
        return sys.modules[mod_name].app
    spec = importlib.util.spec_from_file_location(
        mod_name,
        REPO_ROOT / "mock-server" / "app" / "main.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod.app


@contextmanager
def _key_test_stack(
    *,
    mock_scenario: str | None = None,
    provider_tester: ProviderTester | None = None,
    user_max: int = 20,
    ip_max: int = 50,
    timeout_seconds: float = 2.0,
) -> Iterator[tuple[TestClient, InMemoryVaultRepository]]:
    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)
    vault_repo = InMemoryVaultRepository()

    broker_app = create_broker_app(
        cfg=BrokerSettings(service_auth_public_key=pub_b64),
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

    mock_app = _load_mock_server_app()
    active_tester = provider_tester or HttpProviderTester(
        app_env="test",
        mock_provider_url="http://mock-server.test",
        registry_dir=REPO_ROOT / "registry",
        timeout_seconds=timeout_seconds,
        transport=httpx.ASGITransport(app=mock_app),
        mock_scenario_header=mock_scenario,
    )

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
        key_test_rate_limit_user_max=user_max,
        key_test_rate_limit_ip_max=ip_max,
    )
    auth_repo = InMemoryAuthRepository(metadata_source=vault_repo)
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(ip_max=200, account_max=200),
        key_test_rate_limiter=InMemoryAuthRateLimiter(
            window_seconds=60,
            ip_max=ip_max,
            account_max=user_max,
            lockout_threshold=9999,
            lockout_base_seconds=1,
        ),
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        provider_tester=active_tester,
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
    )
    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        yield client, vault_repo


def _login_and_store_key(
    client: TestClient,
    email: str,
    api_key: str = "gsk_valid_test_key_12345678",
) -> tuple[str, str]:
    client.cookies.clear()
    client.post(
        "/v1/auth/signup",
        json={
            "email": email,
            "password": "CorrectHorseBattery99!",
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    login = client.post(
        "/v1/auth/login",
        json={
            "email": email,
            "password": "CorrectHorseBattery99!",
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert login.status_code == 200
    csrf = str(login.json()["csrf_token"])

    reauth = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": "CorrectHorseBattery99!"},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert reauth.status_code == 200
    csrf = str(reauth.json()["csrf_token"])
    grant = str(reauth.json()["reauth_token"])

    stored = client.post(
        "/v1/keys",
        json={"provider_id": "groq", "api_key": api_key},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Reauth-Token": grant},
    )
    assert stored.status_code == 201
    return str(stored.json()["key_id"]), csrf


def test_key_test_ok_writes_audit_log_and_returns_only_outcome_and_message() -> None:
    with _key_test_stack(mock_scenario="mock-ok") as (client, vault_repo):
        key_id, csrf = _login_and_store_key(client, "ok-user@example.com")
        res = client.post(
            f"/v1/keys/{key_id}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res.status_code == 200
        body = res.json()
        assert set(body.keys()) == {"outcome", "message"}
        assert body["outcome"] == "ok"
        assert "gsk_valid_test_key_12345678" not in res.text
        assert vault_repo.key_metadata[key_id].status == "active"
        test_events = [
            a for a in vault_repo.audit_log if a.event == "test" and a.key_id == key_id
        ]
        assert len(test_events) == 1


def test_key_test_401_and_403_mark_key_metadata_invalid() -> None:
    for scenario in ("mock-401", "mock-403"):
        with _key_test_stack(mock_scenario=scenario) as (client, vault_repo):
            key_id, csrf = _login_and_store_key(client, f"{scenario}@example.com")
            res = client.post(
                f"/v1/keys/{key_id}/test",
                headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
            )
            assert res.status_code == 200
            body = res.json()
            assert body["outcome"] == "invalid"
            assert "Simulated" not in body["message"]
            assert vault_repo.key_metadata[key_id].status == "invalid"
            assert any(
                a.event == "test" and a.key_id == key_id for a in vault_repo.audit_log
            )


def test_key_test_mock_429_503_and_timeout_outcomes() -> None:
    with _key_test_stack(mock_scenario="mock-429-rpm") as (client, _):
        key_id, csrf = _login_and_store_key(client, "rl@example.com")
        res = client.post(
            f"/v1/keys/{key_id}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res.status_code == 200
        assert res.json()["outcome"] == "rate_limited"

    with _key_test_stack(mock_scenario="mock-503") as (client, _):
        key_id, csrf = _login_and_store_key(client, "err@example.com")
        res = client.post(
            f"/v1/keys/{key_id}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res.status_code == 200
        assert res.json()["outcome"] == "provider_error"

    def _raise_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    timeout_tester = HttpProviderTester(
        app_env="test",
        mock_provider_url="http://mock-server.test",
        registry_dir=REPO_ROOT / "registry",
        timeout_seconds=0.1,
        transport=httpx.MockTransport(_raise_timeout),
    )
    with _key_test_stack(provider_tester=timeout_tester) as (client, _):
        key_id, csrf = _login_and_store_key(client, "to@example.com")
        res = client.post(
            f"/v1/keys/{key_id}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res.status_code == 200
        assert res.json()["outcome"] == "timeout"


def test_key_test_per_user_and_per_ip_rate_limits_return_429_with_retry_after() -> None:
    # 1. Per-user rate limit (user_max=2, ip_max=50)
    with _key_test_stack(mock_scenario="mock-ok", user_max=2, ip_max=50) as (client, _):
        key_id, csrf = _login_and_store_key(client, "user-rl@example.com")
        for _ in range(2):
            assert (
                client.post(
                    f"/v1/keys/{key_id}/test",
                    headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
                ).status_code
                == 200
            )
        blocked = client.post(
            f"/v1/keys/{key_id}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1

    # 2. Per-IP rate limit across two distinct users (user_max=10, ip_max=2)
    with _key_test_stack(mock_scenario="mock-ok", user_max=10, ip_max=2) as (client, _):
        key_a, csrf_a = _login_and_store_key(client, "ip-a@example.com")
        assert (
            client.post(
                f"/v1/keys/{key_a}/test",
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": csrf_a,
                    "X-Forwarded-For": "203.0.113.42",
                },
            ).status_code
            == 200
        )
        key_b, csrf_b = _login_and_store_key(client, "ip-b@example.com")
        assert (
            client.post(
                f"/v1/keys/{key_b}/test",
                headers={
                    "Origin": ORIGIN,
                    "X-CSRF-Token": csrf_b,
                    "X-Forwarded-For": "203.0.113.42",
                },
            ).status_code
            == 200
        )
        ip_blocked = client.post(
            f"/v1/keys/{key_b}/test",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b,
                "X-Forwarded-For": "203.0.113.42",
            },
        )
        assert ip_blocked.status_code == 429
        assert int(ip_blocked.headers["retry-after"]) >= 1


def test_key_test_returns_404_for_other_users_key_or_missing_key() -> None:
    with _key_test_stack(mock_scenario="mock-ok") as (client, _):
        key_owner, _ = _login_and_store_key(client, "owner@example.com")
        _, csrf_other = _login_and_store_key(client, "other@example.com")

        # Another user's key_id -> 404
        res_other = client.post(
            f"/v1/keys/{key_owner}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_other},
        )
        assert res_other.status_code == 404

        # Nonexistent key_id -> 404
        res_missing = client.post(
            f"/v1/keys/{uuid.uuid4()}/test",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_other},
        )
        assert res_missing.status_code == 404
