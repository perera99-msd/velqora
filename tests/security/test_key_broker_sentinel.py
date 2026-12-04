"""Sentinel secret-leak test: fake key must NEVER appear in logs or error responses."""

from __future__ import annotations

import logging
import uuid

import pytest
from app.core.anomaly import (
    DecryptRateMonitor,
    InMemorySlidingWindowCounter,
    LoggingAlertSink,
)
from app.core.config import BrokerSettings, KeyRef
from app.core.service_auth import InMemoryReplayStore, sign_service_token
from app.db.repository import InMemoryVaultRepository
from app.main import create_app
from conftest import StubLocalKms, generate_ed25519_pair
from fastapi.testclient import TestClient

SENTINEL = "gsk_SENTINEL_NEVER_LEAK_0123456789abcdef"


class _ExplodingKms(StubLocalKms):
    async def wrap(self, dek: bytes, key_ref: KeyRef) -> bytes:
        del dek, key_ref
        raise RuntimeError(f"Simulated KMS failure mentioning {SENTINEL}")


def test_sentinel_key_never_appears_in_logs_or_error_responses(
    caplog: pytest.LogCaptureFixture,
) -> None:
    priv, pub_b64 = generate_ed25519_pair()
    cfg = BrokerSettings(service_auth_public_key=pub_b64)
    repo = InMemoryVaultRepository()
    kms = StubLocalKms()
    replay = InMemoryReplayStore()
    monitor = DecryptRateMonitor(
        counter=InMemorySlidingWindowCounter(),
        alert_sink=LoggingAlertSink(),
        window_seconds=60,
        user_threshold=1,
        global_threshold=2,
    )
    app = create_app(
        cfg=cfg, repo=repo, kms=kms, replay_store=replay, rate_monitor=monitor
    )
    client = TestClient(app, raise_server_exceptions=False)

    caplog.set_level(logging.DEBUG)

    user_id = str(uuid.uuid4())
    responses: list[str] = []

    with client:
        # 1. 401 unauthorized with sentinel in body
        r401 = client.post(
            "/internal/v1/keys/store",
            json={"user_id": user_id, "provider_id": "groq", "plaintext": SENTINEL},
        )
        responses.append(r401.text)

        # 2. 422 validation error (invalid UUID) alongside sentinel plaintext
        r422 = client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": "not-a-uuid",
                "provider_id": "groq",
                "plaintext": SENTINEL,
            },
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='store')}"
            },
        )
        assert r422.status_code == 422
        responses.append(r422.text)

        # 3. 201 store + metadata check
        r201 = client.post(
            "/internal/v1/keys/store",
            json={"user_id": user_id, "provider_id": "groq", "plaintext": SENTINEL},
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='store')}"
            },
        )
        assert r201.status_code == 201
        responses.append(r201.text)
        key_id = r201.json()["key_id"]

        # 4. 404 replace non-existent key with sentinel
        r404 = client.post(
            "/internal/v1/keys/replace",
            json={
                "user_id": user_id,
                "key_id": str(uuid.uuid4()),
                "plaintext": SENTINEL,
            },
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='replace')}"
            },
        )
        assert r404.status_code == 404
        responses.append(r404.text)

        # 5. 503 kill-switch active with sentinel
        cfg.key_broker_kill_switch = True
        r503 = client.post(
            "/internal/v1/keys/store",
            json={"user_id": user_id, "provider_id": "groq", "plaintext": SENTINEL},
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='store')}"
            },
        )
        assert r503.status_code == 503
        responses.append(r503.text)
        cfg.key_broker_kill_switch = False

        # 6. Trigger anomaly logging (threshold=1) then assert logs remain scrubbed
        for _ in range(2):
            client.post(
                "/internal/v1/keys/unwrap-for-call",
                json={"user_id": user_id, "key_id": key_id, "provider_id": "groq"},
                headers={
                    "Authorization": f"Bearer {sign_service_token(priv, scope='unwrap')}"
                },
            )

    # 7. 500 internal exception path where upstream KMS error message contains sentinel
    exploding_app = create_app(
        cfg=cfg,
        repo=repo,
        kms=_ExplodingKms(),
        replay_store=InMemoryReplayStore(),
        rate_monitor=monitor,
    )
    with TestClient(exploding_app, raise_server_exceptions=False) as err_client:
        r500 = err_client.post(
            "/internal/v1/keys/store",
            json={
                "user_id": str(uuid.uuid4()),
                "provider_id": "groq",
                "plaintext": SENTINEL,
            },
            headers={
                "Authorization": f"Bearer {sign_service_token(priv, scope='store')}"
            },
        )
        assert r500.status_code == 500
        responses.append(r500.text)

    for body_text in responses:
        assert SENTINEL not in body_text
        assert "gsk_SENTINEL" not in body_text

    # Formatter scrubs secrets when emitting JSON logs
    from app.core.logging import RedactingJsonFormatter

    formatter = RedactingJsonFormatter()
    for record in caplog.records:
        formatted = formatter.format(record)
        assert SENTINEL not in formatted
        assert "gsk_SENTINEL" not in formatted
