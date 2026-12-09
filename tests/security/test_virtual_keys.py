"""Sprint 6 Part A security tests: Hub Virtual API Keys (uah_...), Tier 3/4 Paid Escalation & RLS.

Covers:
- Virtual key lifecycle: step-up re-auth enforcement, one-time token display, hash-only storage,
  GET /v1/virtual-keys never exposing raw token or SHA-256 hash.
- Dual gateway auth: POST /v1/chat/completions and GET /v1/models succeed with
  Authorization: Bearer uah_... (no browser cookies or CSRF needed), enforce scopes (403),
  allowed_agent_modes (403), per-key RPM rate limits (429), last_used_at tracking, and
  revoked/expired rejection (401).
- Cross-tenant isolation (404 on cross-tenant revoke, isolated listings).
- Tier 4 Zero-Burn Paid Escalation guard: Auto Mode skips Tier 4 Anthropic/OpenAI when
  allow_paid_escalation=false (even on Tier 1-2 429s), escalates cleanly after Tier 1-2 cooldowns
  when allow_paid_escalation=true (tagging paid_escalation: true in velqora_meta), and permits
  explicit manual Tier 4 model selection.
- Tier 3 & Tier 4 registry verification, OpenAPI 3.1 contract validation, and secret hygiene
  (uah_SENTINEL_0123456789abcdef and Tier 4 test keys never appear in logs, errors, or listings).
- Live PostgreSQL FORCE ROW LEVEL SECURITY, broker_role denial, and Alembic downgrade/upgrade
  (mandatory when REQUIRE_POSTGRES_TESTS=1).
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import logging
import os
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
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

from api.app.auth.virtual_keys import InMemoryVirtualKeyRateLimiter, hash_virtual_key
from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.redaction import redact_string as api_redact_string
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.db.virtual_keys_repository import (
    InMemoryVirtualKeysRepository,
    PostgresVirtualKeysRepository,
)
from api.app.gateway.registry import get_provider_catalog_map
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider

REPO_ROOT = Path(__file__).resolve().parents[2]
UAH_SENTINEL = "uah_SENTINEL_0123456789abcdef"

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


def _load_mock_server() -> Any:
    mod_name = "velqora_mock_server_s6_vk"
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
def _integrated_s6_stack() -> Iterator[
    tuple[
        TestClient,
        TestClient,
        InMemoryVaultRepository,
        InMemoryVirtualKeysRepository,
        InMemoryProviderHealthTracker,
    ]
]:
    """Spin up integrated Zone 3 API + Zone 4 Key Broker + Mock Provider with two TestClients."""
    mock_srv = _load_mock_server()
    mock_transport = httpx.ASGITransport(app=mock_srv.app)

    priv, pub_b64 = generate_ed25519_pair()
    priv_b64 = export_ed25519_private_b64(priv)

    vault_repo = InMemoryVaultRepository()
    auth_repo = InMemoryAuthRepository(metadata_source=vault_repo)
    vk_repo = InMemoryVirtualKeysRepository()
    vk_limiter = InMemoryVirtualKeyRateLimiter(window_seconds=60)
    email_provider = _MemoryEmailProvider()

    broker_app = create_broker_app(
        cfg=BrokerSettings(service_auth_public_key=pub_b64),
        repo=vault_repo,
        kms=StubLocalKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=DecryptRateMonitor(
            counter=InMemorySlidingWindowCounter(),
            alert_sink=LoggingAlertSink(),
            window_seconds=60,
            user_threshold=200,
            global_threshold=500,
        ),
    )

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_rate_limit_window_seconds=60,
        chat_rate_limit_user_max=100,
        chat_rate_limit_ip_max=200,
        chat_max_failover_attempts=3,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    health_tracker = InMemoryProviderHealthTracker(
        default_cooldown_seconds=60,
        failure_threshold=2,
        failure_window_seconds=120,
        circuit_open_seconds=60,
    )
    chat_limiter = InMemoryAuthRateLimiter(
        window_seconds=60,
        ip_max=200,
        account_max=100,
        lockout_threshold=9999,
        lockout_base_seconds=1,
    )

    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=auth_repo,
        virtual_keys_repo=vk_repo,
        virtual_key_rate_limiter=vk_limiter,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(
            window_seconds=60,
            ip_max=200,
            account_max=100,
            lockout_threshold=9999,
            lockout_base_seconds=1,
        ),
        email_provider=email_provider,
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        chat_rate_limiter=chat_limiter,
        health_tracker=health_tracker,
        provider_transport=mock_transport,
    )

    with (
        TestClient(broker_app),
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        yield client_a, client_b, vault_repo, vk_repo, health_tracker


def _signup_login_and_reauth(client: TestClient, email_addr: str) -> tuple[str, str]:
    password = "CorrectHorseBattery99!"
    res_signup = client.post(
        "/v1/auth/signup",
        json={
            "email": email_addr,
            "password": password,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert res_signup.status_code == 202

    res_login = client.post(
        "/v1/auth/login",
        json={
            "email": email_addr,
            "password": password,
            "turnstile_token": "mock-turnstile-pass",
        },
        headers={"Origin": ORIGIN},
    )
    assert res_login.status_code == 200
    csrf = str(res_login.json()["csrf_token"])

    res_reauth = client.post(
        "/v1/auth/reauth",
        json={"method": "password", "assertion": password},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
    )
    assert res_reauth.status_code == 200, res_reauth.text
    reauth_data = res_reauth.json()
    return str(reauth_data["csrf_token"]), str(reauth_data["reauth_token"])


def _connect_provider_key(
    client: TestClient,
    *,
    csrf: str,
    reauth: str,
    provider_id: str,
    plaintext: str,
) -> str:
    res = client.post(
        "/v1/keys",
        json={"provider_id": provider_id, "api_key": plaintext},
        headers={"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Reauth-Token": reauth},
    )
    assert res.status_code == 201, res.text
    return str(res.json()["key_id"])


def test_virtual_key_lifecycle_stepup_scopes_rpm_expiry_and_tenant_isolation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify full uah_... lifecycle, dual auth, scopes, agent modes, RPM, expiry & isolation."""
    caplog.set_level(logging.INFO)
    with _integrated_s6_stack() as (client_a, client_b, _vault, vk_repo, _health):
        csrf_a, reauth_a = _signup_login_and_reauth(client_a, "vk-owner-a@example.com")
        csrf_b, reauth_b = _signup_login_and_reauth(client_b, "vk-owner-b@example.com")

        # Connect 2 Tier 1 keys for User A so chat workspace gate passes
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="groq",
            plaintext="test-groq-key-alpha-12345678",
        )
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="google-ai-studio",
            plaintext="test-google-key-alpha-12345678",
        )

        # 1. Step-up re-auth is mandatory for minting virtual keys
        no_reauth = client_a.post(
            "/v1/virtual-keys",
            json={"name": "Missing Reauth"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert no_reauth.status_code == 403

        # 2. Mint scoped virtual key with rpm_limit=2 and coding-only agent mode
        mint_res = client_a.post(
            "/v1/virtual-keys",
            json={
                "name": "VS Code Extension",
                "scopes": ["chat.completions", "models.read"],
                "allowed_agent_modes": ["coding"],
                "rpm_limit": 2,
                "expires_in_days": 30,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert mint_res.status_code == 201, mint_res.text
        minted = mint_res.json()
        raw_token = minted["token"]
        vk_id = minted["virtual_key_id"]
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

        assert raw_token.startswith("uah_")
        assert len(raw_token) >= 40
        assert minted["key_prefix"] == raw_token[:10]
        assert minted["secret_shown_once"] is True
        assert minted["status"] == "active"

        # 3. GET /v1/virtual-keys NEVER returns raw token or SHA-256 hash
        list_res = client_a.get("/v1/virtual-keys")
        assert list_res.status_code == 200
        assert raw_token not in list_res.text
        assert token_hash not in list_res.text
        items = list_res.json()["virtual_keys"]
        assert len(items) == 1
        assert items[0]["virtual_key_id"] == vk_id
        assert items[0]["key_prefix"] == raw_token[:10]
        assert items[0]["last_used_at"] is None

        # 4. External client (NO cookies, NO Origin, NO CSRF) authenticates via Bearer uah_...
        with TestClient(client_a.app, base_url="https://testserver") as ext_client:
            # 4a. GET /v1/models succeeds and reflects User A's active keys
            models_res = ext_client.get(
                "/v1/models",
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            assert models_res.status_code == 200, models_res.text
            by_prov = {p["provider_id"]: p for p in models_res.json()["providers"]}
            assert by_prov["groq"]["user_has_key"] is True
            assert by_prov["google-ai-studio"]["user_has_key"] is True

            # 4b. Disallowed agent mode is blocked with 403
            mode_denied = ext_client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "agent_mode": "general",
                    "messages": [{"role": "user", "content": "Hello"}],
                },
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            assert mode_denied.status_code == 403
            assert (
                mode_denied.json()["error"]["code"]
                == "VIRTUAL_KEY_AGENT_MODE_FORBIDDEN"
            )

            # 4c. RPM limit=2 exceeded on 3rd request -> 429 with Retry-After
            rpm_hit = ext_client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "agent_mode": "coding",
                    "messages": [{"role": "user", "content": "Write fizzbuzz"}],
                },
                headers={"Authorization": f"Bearer {raw_token}"},
            )
            assert rpm_hit.status_code == 429
            assert "Retry-After" in rpm_hit.headers

        # Verify last_used_at was updated
        after_use = client_a.get("/v1/virtual-keys").json()["virtual_keys"][0]
        assert after_use["last_used_at"] is not None

        # 5. Mint a fresh key with rpm_limit=20 for chat success + scope enforcement checks
        chat_key_res = client_a.post(
            "/v1/virtual-keys",
            json={
                "name": "CLI Full Key",
                "scopes": ["chat.completions"],
                "rpm_limit": 20,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert chat_key_res.status_code == 201
        chat_only_token = chat_key_res.json()["token"]

        models_only_res = client_a.post(
            "/v1/virtual-keys",
            json={
                "name": "Readonly Models Key",
                "scopes": ["models.read"],
                "rpm_limit": 20,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert models_only_res.status_code == 201
        models_only_token = models_only_res.json()["token"]

        with TestClient(client_a.app, base_url="https://testserver") as ext_client:
            # Chat succeeds with chat.completions scope and no cookies/CSRF
            ok_chat = ext_client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "Ping via virtual key"}],
                },
                headers={"Authorization": f"Bearer {chat_only_token}"},
            )
            assert ok_chat.status_code == 200, ok_chat.text
            assert ok_chat.json()["velqora_meta"]["paid_escalation"] is False

            # Missing models.read scope -> 403 on GET /v1/models
            no_models_scope = ext_client.get(
                "/v1/models",
                headers={"Authorization": f"Bearer {chat_only_token}"},
            )
            assert no_models_scope.status_code == 403

            # Missing chat.completions scope -> 403 on POST /v1/chat/completions
            no_chat_scope = ext_client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "Blocked"}],
                },
                headers={"Authorization": f"Bearer {models_only_token}"},
            )
            assert no_chat_scope.status_code == 403

        # 6. Cross-tenant isolation: User B cannot list or revoke User A's virtual keys
        assert client_b.get("/v1/virtual-keys").json()["virtual_keys"] == []
        cross_revoke = client_b.delete(
            f"/v1/virtual-keys/{vk_id}",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_b,
                "X-Reauth-Token": reauth_b,
            },
        )
        assert cross_revoke.status_code == 404

        # 7. Revoking requires step-up re-auth and immediately invalidates Bearer auth (401)
        revoke_no_reauth = client_a.delete(
            f"/v1/virtual-keys/{chat_key_res.json()['virtual_key_id']}",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert revoke_no_reauth.status_code == 403

        revoke_ok = client_a.delete(
            f"/v1/virtual-keys/{chat_key_res.json()['virtual_key_id']}",
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Reauth-Token": reauth_a,
            },
        )
        assert revoke_ok.status_code == 200
        assert revoke_ok.json()["status"] == "revoked"

        with TestClient(client_a.app, base_url="https://testserver") as ext_client:
            revoked_call = ext_client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "After revoke"}],
                },
                headers={"Authorization": f"Bearer {chat_only_token}"},
            )
            assert revoked_call.status_code == 401

        # 8. Expired key is rejected with 401
        exp_rec = asyncio.run(
            vk_repo.get_virtual_key_by_hash(hash_virtual_key(models_only_token))
        )
        assert exp_rec is not None
        exp_rec.expires_at = datetime.now(UTC) - timedelta(seconds=5)

        with TestClient(client_a.app, base_url="https://testserver") as ext_client:
            expired_call = ext_client.get(
                "/v1/models",
                headers={"Authorization": f"Bearer {models_only_token}"},
            )
            assert expired_call.status_code == 401

        # Raw virtual key tokens must never appear in logs
        all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert raw_token not in all_logs
        assert chat_only_token not in all_logs
        assert models_only_token not in all_logs


def test_tier4_zero_burn_paid_escalation_guard_and_opt_in() -> None:
    """Verify Zero-Burn Paid Escalation guard for Tier 4 Anthropic/OpenAI & manual override."""
    with _integrated_s6_stack() as (client_a, _client_b, _vault, _vk_repo, health):
        csrf_a, reauth_a = _signup_login_and_reauth(client_a, "tier4-guard@example.com")

        # Connect 2 Tier 1 keys (Groq, Google) + 2 Tier 4 paid keys (Anthropic, OpenAI)
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="groq",
            plaintext="test-groq-key-tier4-12345678",
        )
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="google-ai-studio",
            plaintext="test-google-key-tier4-12345678",
        )
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="anthropic",
            plaintext="test-anthropic-key-tier4-12345678",
        )
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="openai",
            plaintext="test-openai-key-tier4-12345678",
        )

        # Default routing settings: allow_paid_escalation=False, privacy_shield=False
        prefs_res = client_a.get("/v1/settings/routing")
        assert prefs_res.status_code == 200
        assert prefs_res.json()["allow_paid_escalation"] is False
        assert prefs_res.json()["privacy_shield"] is False

        # 1. With allow_paid_escalation=False, Tier 1-2 hitting 429 MUST NOT escalate to Tier 4
        #    (even if request payload attempts to pass allow_paid_escalation=True!)
        rl_scenarios = json.dumps(
            {"groq": "mock-429-rpm", "google-ai-studio": "mock-429-rpm"}
        )
        blocked_res = client_a.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "allow_paid_escalation": True,
                "messages": [{"role": "user", "content": "Do not burn paid credits"}],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Mock-Provider-Scenarios": rl_scenarios,
            },
        )
        assert blocked_res.status_code == 429, blocked_res.text
        assert blocked_res.json()["error"]["code"] == "ALL_PROVIDERS_RATE_LIMITED"

        # 2. Manual explicit selection of a Tier 4 model succeeds even with escalation disabled
        manual_paid = client_a.post(
            "/v1/chat/completions",
            json={
                "model": "claude-sonnet-4-5",
                "messages": [{"role": "user", "content": "Explicit Claude call"}],
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert manual_paid.status_code == 200, manual_paid.text
        manual_meta = manual_paid.json()["velqora_meta"]
        assert manual_meta["provider_id"] == "anthropic"
        assert manual_meta["tier"] == "tier_4"
        assert manual_meta["paid_escalation"] is False

        # 3. User explicitly opts in to Paid Escalation via PATCH /v1/settings/routing
        patch_res = client_a.patch(
            "/v1/settings/routing",
            json={"allow_paid_escalation": True},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert patch_res.status_code == 200
        assert patch_res.json()["allow_paid_escalation"] is True

        # 4. Because Tier 1 keys are currently cooling down from step 1, Auto Mode escalates cleanly
        #    to Tier 4 and tags paid_escalation=True in velqora_meta!
        escalated_res = client_a.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [
                    {"role": "user", "content": "Escalate after Tier 1 cooldown"}
                ],
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert escalated_res.status_code == 200, escalated_res.text
        esc_meta = escalated_res.json()["velqora_meta"]
        assert esc_meta["tier"] == "tier_4"
        assert esc_meta["provider_id"] in {"anthropic", "openai"}
        assert esc_meta["paid_escalation"] is True

        # 5. Also verify live 429 failover -> Tier 4 escalation when Tier 1 starts healthy
        health._cooldowns.clear()
        live_esc = client_a.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [
                    {"role": "user", "content": "Live 429 then paid escalation"}
                ],
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf_a,
                "X-Mock-Provider-Scenarios": rl_scenarios,
            },
        )
        assert live_esc.status_code == 200, live_esc.text
        live_meta = live_esc.json()["velqora_meta"]
        assert live_meta["tier"] == "tier_4"
        assert live_meta["paid_escalation"] is True
        assert live_meta["failover_count"] == 2

        # 6. When free Tier 1 keys are healthy again, Auto Mode prefers free Tier 1 over Tier 4
        health._cooldowns.clear()
        free_first = client_a.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [
                    {"role": "user", "content": "Prefer free tier when healthy"}
                ],
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert free_first.status_code == 200, free_first.text
        free_meta = free_first.json()["velqora_meta"]
        assert free_meta["tier"] == "tier_1"
        assert free_meta["paid_escalation"] is False


def test_tier3_and_tier4_registry_contract_and_uah_secret_hygiene(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Verify Tier 3/4 registry entries, OpenAPI 3.1 validity, and uah_ sentinel scrubbing."""
    caplog.set_level(logging.DEBUG)

    # 1. OpenAPI 3.1 validation
    spec = yaml.safe_load(
        (REPO_ROOT / "docs" / "openapi" / "v1.yaml").read_text(encoding="utf-8")
    )
    validate_openapi(spec)
    assert "/v1/virtual-keys" in spec["paths"]
    assert "/v1/virtual-keys/{virtual_key_id}" in spec["paths"]
    assert "/v1/settings/routing" in spec["paths"]

    # 2. Verify all required Tier 3 and Tier 4 providers exist with accurate tier & paid_only flags
    catalog = get_provider_catalog_map()
    expected_tier3 = {
        "deepgram",
        "assemblyai",
        "gradium",
        "sarvam-ai",
        "cohere-trial",
        "jina-ai",
        "pollinations",
        "runware",
        "agnes-ai",
        "bigmodel-cn",
        "alibaba-model-studio-sg",
    }
    expected_tier4 = {
        "anthropic",
        "openai",
        "deepseek-official",
        "google-gemini-paid",
        "openrouter-paid",
    }
    for pid in expected_tier3:
        assert pid in catalog, f"Missing Tier 3 provider: {pid}"
        assert catalog[pid].tier == "tier_3"
        assert catalog[pid].paid_only is False
    for pid in expected_tier4:
        assert pid in catalog, f"Missing Tier 4 provider: {pid}"
        assert catalog[pid].tier == "tier_4"
        assert catalog[pid].paid_only is True

    # 3. Sentinel uah_SENTINEL_0123456789abcdef scrubbed by api/ and key-broker/ redaction
    assert UAH_SENTINEL not in api_redact_string(f"Failed auth for {UAH_SENTINEL}")

    # Load key-broker redaction module independently to verify Zone 4 scrubbing too
    kb_mod_name = "velqora_kb_redaction_s6_check"
    kb_spec = importlib.util.spec_from_file_location(
        kb_mod_name,
        REPO_ROOT / "key-broker" / "app" / "core" / "redaction.py",
    )
    assert kb_spec is not None and kb_spec.loader is not None
    kb_mod = importlib.util.module_from_spec(kb_spec)
    kb_spec.loader.exec_module(kb_mod)
    assert UAH_SENTINEL not in kb_mod.redact_string(f"Zone 4 saw {UAH_SENTINEL}")

    # 4. Sentinel never leaks in error responses or logs when sent as invalid Bearer / header
    with _integrated_s6_stack() as (client_a, _client_b, _vault, _vk_repo, _health):
        csrf_a, reauth_a = _signup_login_and_reauth(client_a, "hygiene@example.com")
        _connect_provider_key(
            client_a,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="deepseek-official",
            plaintext="test-deepseek-key-sentinel-9999",
        )

        with TestClient(client_a.app, base_url="https://testserver") as ext_client:
            bad_res = ext_client.post(
                "/v1/chat/completions",
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
                headers={
                    "Authorization": f"Bearer {UAH_SENTINEL}",
                    "X-Request-Id": f"req-{UAH_SENTINEL}",
                },
            )
            assert bad_res.status_code == 401
            assert UAH_SENTINEL not in bad_res.text

        all_logs = "\n".join(rec.getMessage() for rec in caplog.records)
        assert UAH_SENTINEL not in all_logs
        assert "test-deepseek-key-sentinel-9999" not in all_logs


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
async def test_postgres_virtual_keys_rls_broker_denial_and_alembic_downgrade() -> None:
    """Verify FORCE RLS, broker_role denial, and Alembic downgrade/upgrade on live Postgres."""
    web_conn = await _connect_or_skip(WEB_DSN)
    broker_conn = await asyncpg.connect(BROKER_DSN, timeout=2)
    migrator_conn = await asyncpg.connect(MIGRATOR_DSN, timeout=2)

    user_a = str(uuid.uuid4())
    user_b = str(uuid.uuid4())
    web_async_dsn = WEB_DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    vk_repo = PostgresVirtualKeysRepository(web_async_dsn)

    try:
        await migrator_conn.execute(
            "INSERT INTO app.users (user_id, email) VALUES ($1::uuid, $2), ($3::uuid, $4)",
            user_a,
            f"vk-rls-a-{user_a[:8]}@example.com",
            user_b,
            f"vk-rls-b-{user_b[:8]}@example.com",
        )

        # 1. broker_role MUST get permission denied on app.virtual_api_keys & app.user_preferences
        for tbl in ("app.virtual_api_keys", "app.user_preferences"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await broker_conn.fetch(f"SELECT * FROM {tbl} LIMIT 1")

        # 2. Verify FORCE ROW LEVEL SECURITY is enabled on both tables
        rls_rows = await migrator_conn.fetch(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'app'
              AND c.relname IN ('virtual_api_keys', 'user_preferences')
            """
        )
        rls_map = {
            r["relname"]: (r["relrowsecurity"], r["relforcerowsecurity"])
            for r in rls_rows
        }
        assert rls_map["virtual_api_keys"] == (True, True)
        assert rls_map["user_preferences"] == (True, True)

        # 3. Create virtual key + routing prefs for User B; User A MUST see zero rows
        fake_hash = hashlib.sha256(f"uah_test_{user_b}".encode()).hexdigest()
        rec_b = await vk_repo.create_virtual_key(
            user_id=user_b,
            name="User B Secret CLI Key",
            key_prefix="uah_test_b",
            sha256_hash=fake_hash,
            scopes=("chat.completions", "models.read"),
            allowed_agent_modes=None,
            rpm_limit=60,
            expires_at=None,
        )
        await vk_repo.update_routing_preferences(
            user_id=user_b,
            allow_paid_escalation=True,
            privacy_shield=True,
        )

        # User A lists keys -> empty; User A revokes User B's key -> None
        assert await vk_repo.list_virtual_keys(user_a) == []
        assert (
            await vk_repo.revoke_virtual_key(
                user_id=user_a, virtual_key_id=rec_b.virtual_key_id
            )
            is None
        )

        # User A routing prefs -> defaults (False, False)
        prefs_a = await vk_repo.get_routing_preferences(user_a)
        assert prefs_a.allow_paid_escalation is False
        assert prefs_a.privacy_shield is False

        # Raw web_role query without app.current_user_id returns 0 rows due to FORCE RLS
        assert await web_conn.fetch("SELECT * FROM app.virtual_api_keys") == []
        assert await web_conn.fetch("SELECT * FROM app.user_preferences") == []

        # Lookup by sha256_hash succeeds via app.current_virtual_key_hash RLS policy
        found = await vk_repo.get_virtual_key_by_hash(fake_hash)
        assert found is not None
        assert found.virtual_key_id == rec_b.virtual_key_id
    finally:
        await migrator_conn.execute(
            "DELETE FROM app.users WHERE user_id IN ($1::uuid, $2::uuid)",
            user_a,
            user_b,
        )
        await vk_repo.close()
        await web_conn.close()
        await broker_conn.close()
        await migrator_conn.close()

    # 4. Verify Alembic downgrade to 20261209_0005 and re-upgrade to head (20261209_0006)
    alembic_env = dict(os.environ)
    alembic_env["DATABASE_URL"] = MIGRATOR_DSN
    proc_down = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "downgrade",
        "20261209_0005",
        cwd=str(REPO_ROOT / "api"),
        env=alembic_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_d, err_d = await proc_down.communicate()
    assert proc_down.returncode == 0, (
        f"alembic downgrade failed: {out_d.decode()} {err_d.decode()}"
    )

    proc_up = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "upgrade",
        "head",
        cwd=str(REPO_ROOT / "api"),
        env=alembic_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out_u, err_u = await proc_up.communicate()
    assert proc_up.returncode == 0, (
        f"alembic upgrade head failed: {out_u.decode()} {err_u.decode()}"
    )
