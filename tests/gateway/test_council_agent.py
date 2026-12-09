"""Parallel 3-Model Council Fan-Out, Partial Failure, Diversity & Secret Hygiene Tests."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from tests.security.test_auth_flows_and_cookies import ORIGIN
from tests.security.test_rag_tenant_isolation import _rag_stack
from tests.security.test_studios_image_and_voice import _add_key, _register_and_reauth

COUNCIL_SENTINEL_SECRET = "E2E_SENTINEL_KEY_COUNCIL_33221100"


def test_council_3_provider_fanout_partial_failure_diversity_and_hygiene(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify 3-provider fan-out + Judge, 1-of-3 partial failure survival, 422 <2 guard & hygiene."""
    with (
        _rag_stack() as (api_app, _media_repo, _rag_repo, _r2, _scan_q),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        csrf, reauth = _register_and_reauth(client, "council-lead@example.com")
        _add_key(client, "google-ai-studio", "test-google-key-c1", csrf, reauth)
        _add_key(client, "groq", COUNCIL_SENTINEL_SECRET, csrf, reauth)
        _add_key(client, "zai", "test-zai-key-c3", csrf, reauth)

        # 1. Full 3-distinct-provider parallel fan-out + 4th Judge synthesis
        res3 = client.post(
            "/v1/agents/council/query",
            json={
                "prompt": "Compare PostgreSQL RLS vs application-layer tenant filtering.",
                "panel_size": 3,
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res3.status_code == 200, res3.text
        body3 = res3.json()
        assert len(body3["responses"]) == 3
        provider_ids = [r["provider_id"] for r in body3["responses"]]
        # Strict provider diversity: never duplicate the same provider_id across slots
        assert len(set(provider_ids)) == 3
        assert set(provider_ids) == {"groq", "google-ai-studio", "zai"}
        assert all(r["status"] == "ok" for r in body3["responses"])
        assert body3["judge"]["synthesis"]
        assert len(body3["judge"]["consensus_highlights"]) >= 1

        # 2. Partial provider failure (429 on Z.ai) still completes with remaining 2 + Judge!
        res_partial = client.post(
            "/v1/agents/council/query",
            json={
                "prompt": "Best zero-trust key rotation cadence for BYOK SaaS?",
                "panel_size": 3,
            },
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {
                        "zai": "mock-429-rpm",
                        "groq": "mock-ok",
                        "google-ai-studio": "mock-ok",
                    }
                ),
            },
        )
        assert res_partial.status_code == 200, res_partial.text
        partial_body = res_partial.json()
        ok_cards = [r for r in partial_body["responses"] if r["status"] == "ok"]
        err_cards = [r for r in partial_body["responses"] if r["status"] != "ok"]
        assert len(ok_cards) == 2
        assert len(err_cards) == 1
        assert err_cards[0]["provider_id"] == "zai"
        assert partial_body["judge"]["synthesis"]
        assert partial_body["routing_meta"]["successful_panel_count"] == 2

        # 3. Secret hygiene: sentinel key never appears in council responses or logs
        assert COUNCIL_SENTINEL_SECRET not in json.dumps(body3)
        assert COUNCIL_SENTINEL_SECRET not in json.dumps(partial_body)
        captured = capsys.readouterr()
        assert COUNCIL_SENTINEL_SECRET not in captured.out
        assert COUNCIL_SENTINEL_SECRET not in captured.err


def test_council_rejects_fewer_than_two_distinct_eligible_providers() -> None:
    """When Privacy Shield leaves only 1 zero-training provider, Council MUST return 422."""
    with (
        _rag_stack() as (api_app, _media_repo, _rag_repo, _r2, _scan_q),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        csrf, reauth = _register_and_reauth(client, "council-min@example.com")
        # User has 2 Tier 1 keys (passes workspace gate), but Google AI Studio is NOT
        # zero-training eligible, leaving only 1 distinct provider (`groq`) under Privacy Shield!
        _add_key(client, "google-ai-studio", "test-google-key-min1", csrf, reauth)
        _add_key(client, "groq", "test-groq-key-min2", csrf, reauth)

        res_422 = client.post(
            "/v1/agents/council/query",
            json={
                "prompt": "Evaluate strict zero-training architectures.",
                "privacy_shield": True,
                "panel_size": 3,
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_422.status_code == 422, res_422.text
        assert res_422.json()["error"]["code"] == "insufficient_council_providers"
