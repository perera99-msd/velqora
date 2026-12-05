"""End-to-end API tests for persistent chat history, folders, branching, search & isolation."""

from __future__ import annotations

import json
import logging

from api.app.db.chat_repository import InMemoryChatRepository
from tests.security.test_auth_flows_and_cookies import ORIGIN
from tests.security.test_chat_failover_and_gate import (
    SENTINEL,
    _add_key,
    _integrated_chat_stack,
    _signup_login_and_reauth,
)


def _headers(csrf: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    base = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
    if extra:
        base.update(extra)
    return base


def test_folders_threads_branching_search_and_interruption_recovery(
    caplog: logging.LogCaptureFixture,
) -> None:
    """Verify folder/thread CRUD, branching trees, FTS search, interrupted stream & continuation."""
    with _integrated_chat_stack() as (client, _vault_repo, _health):
        csrf, reauth = _signup_login_and_reauth(client, "alice@example.com")
        _add_key(client, csrf=csrf, reauth=reauth, provider_id="groq", api_key=SENTINEL)
        _add_key(
            client,
            csrf=csrf,
            reauth=reauth,
            provider_id="google-ai-studio",
            api_key="test-google-key-5555",
        )

        # 1. Folder CRUD
        f1_res = client.post(
            "/v1/folders",
            json={"name": "Architecture", "sort_order": 1},
            headers=_headers(csrf),
        )
        assert f1_res.status_code == 201
        folder_id = f1_res.json()["folder_id"]

        list_f = client.get("/v1/folders")
        assert list_f.status_code == 200
        assert len(list_f.json()["folders"]) == 1

        patch_f = client.patch(
            f"/v1/folders/{folder_id}",
            json={"name": "System Architecture", "sort_order": 2},
            headers=_headers(csrf),
        )
        assert patch_f.status_code == 200
        assert patch_f.json()["name"] == "System Architecture"

        # 2. Thread creation + non-streaming persistence + intent delegation card
        t1_res = client.post(
            "/v1/threads",
            json={
                "title": "PostgreSQL RLS Design",
                "agent_mode": "general",
                "folder_id": folder_id,
            },
            headers=_headers(csrf),
        )
        assert t1_res.status_code == 201
        thread_id = t1_res.json()["thread_id"]
        assert t1_res.json()["folder_id"] == folder_id

        with caplog.at_level(logging.DEBUG):
            comp_res = client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "agent_mode": "general",
                    "thread_id": thread_id,
                    "messages": [
                        {
                            "role": "user",
                            "content": "Please generate an image of a zero-trust architecture",
                        }
                    ],
                },
                headers=_headers(
                    csrf,
                    {
                        "X-Mock-Provider-Scenarios": json.dumps(
                            {"groq": "mock-ok", "google-ai-studio": "mock-ok"}
                        )
                    },
                ),
            )
        assert comp_res.status_code == 200
        comp_body = comp_res.json()
        meta = comp_body["velqora_meta"]
        assert meta["thread_id"] == thread_id
        assert meta["user_message_id"] is not None
        assert meta["assistant_message_id"] is not None
        assert meta["provider_terms"]["training_policy"] == "zero_training"
        assert meta["provider_terms"]["commercial_ok"] is True
        assert meta["delegation"]["intent"] == "image_gen"
        assert meta["delegation"]["has_compatible_key"] is False
        assert meta["delegation"]["onboarding_route"] == "/onboarding"

        # 3. Conversation branching: create sibling user branch and verify branch_groups
        user_msg_id = meta["user_message_id"]
        branch_res = client.post(
            f"/v1/threads/{thread_id}/messages/{user_msg_id}/branch",
            json={
                "content": "Actually, explain pgvector cosine indexing instead.",
                "metadata_json": {
                    "api_key": SENTINEL,
                    "note": f"redacted check {SENTINEL}",
                },
            },
            headers=_headers(csrf),
        )
        assert branch_res.status_code == 201
        branch_msg = branch_res.json()
        assert branch_msg["parent_message_id"] is None
        assert "api_key" not in branch_msg["metadata_json"]
        assert SENTINEL not in json.dumps(branch_msg)

        detail_res = client.get(f"/v1/threads/{thread_id}")
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert len(detail["messages"]) == 3
        assert len(detail["branch_groups"]["root"]) == 2
        assert user_msg_id in detail["branch_groups"]["root"]
        assert branch_msg["message_id"] in detail["branch_groups"]["root"]

        # 4. Full-text search across thread titles AND message bodies
        search_title = client.get("/v1/threads", params={"q": "RLS"})
        assert search_title.status_code == 200
        assert search_title.json()["total"] == 1
        assert search_title.json()["threads"][0]["thread_id"] == thread_id

        search_body = client.get("/v1/threads", params={"q": "pgvector"})
        assert search_body.status_code == 200
        assert search_body.json()["total"] == 1
        assert search_body.json()["threads"][0]["thread_id"] == thread_id

        # Sentinel secret must never appear in search results, detail payloads, or logs
        assert SENTINEL not in json.dumps(search_body.json())
        assert SENTINEL not in json.dumps(detail)
        assert SENTINEL not in caplog.text

        # 5. Mid-stream interruption persistence + continuation recovery
        t2_res = client.post(
            "/v1/threads",
            json={"title": "Interrupted Stream Thread", "agent_mode": "general"},
            headers=_headers(csrf),
        )
        assert t2_res.status_code == 201
        t2_id = t2_res.json()["thread_id"]

        # Force primary provider mid-stream error and secondary provider 503 so recovery exhausts
        with client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "auto",
                "stream": True,
                "thread_id": t2_id,
                "messages": [{"role": "user", "content": "Stream a long explanation"}],
            },
            headers=_headers(
                csrf,
                {
                    "X-Mock-Provider-Scenarios": json.dumps(
                        {
                            "groq": "mock-midstream-error",
                            "google-ai-studio": "mock-503",
                        }
                    )
                },
            ),
        ) as stream_res:
            assert stream_res.status_code == 200
            raw_sse = "".join(stream_res.iter_text())
            assert "event: velqora.error" in raw_sse
            assert "STREAM_INTERRUPTED" in raw_sse

        t2_detail = client.get(f"/v1/threads/{t2_id}").json()
        asst_msgs = [m for m in t2_detail["messages"] if m["role"] == "assistant"]
        assert len(asst_msgs) == 1
        interrupted_msg = asst_msgs[0]
        assert interrupted_msg["status"] == "interrupted"
        assert "Partial tokens received" in interrupted_msg["content"]
        assert interrupted_msg["provider_error_code"] is not None

        # Continue from the interrupted message using a healthy provider
        with client.stream(
            "POST",
            "/v1/chat/completions",
            json={
                "model": "auto",
                "stream": True,
                "thread_id": t2_id,
                "continue_message_id": interrupted_msg["message_id"],
                "messages": [{"role": "user", "content": "Stream a long explanation"}],
            },
            headers=_headers(
                csrf,
                {
                    "X-Mock-Provider-Scenarios": json.dumps(
                        {
                            "groq": "mock-continuation-overlap",
                            "google-ai-studio": "mock-continuation-overlap",
                        }
                    )
                },
            ),
        ) as cont_res:
            assert cont_res.status_code == 200
            _ = "".join(cont_res.iter_text())

        t2_after = client.get(f"/v1/threads/{t2_id}").json()
        asst_after = [m for m in t2_after["messages"] if m["role"] == "assistant"]
        assert len(asst_after) == 1
        assert asst_after[0]["status"] == "completed"
        assert asst_after[0]["provider_error_code"] is None
        assert "Partial tokens received" in asst_after[0]["content"]
        assert "recovered cleanly." in asst_after[0]["content"]
        assert asst_after[0]["content"].count("Partial tokens received") == 1

        # 6. Thread update (pin, archive, move/unassign) + Folder delete unassigns threads
        patch_t = client.patch(
            f"/v1/threads/{thread_id}",
            json={"title": "Renamed RLS Design", "pinned": True, "archived": True},
            headers=_headers(csrf),
        )
        assert patch_t.status_code == 200
        assert patch_t.json()["pinned"] is True
        assert patch_t.json()["archived_at"] is not None

        # Archived thread excluded by default, visible when include_archived=true
        assert all(
            t["thread_id"] != thread_id
            for t in client.get("/v1/threads").json()["threads"]
        )
        assert any(
            t["thread_id"] == thread_id
            for t in client.get(
                "/v1/threads", params={"include_archived": "true"}
            ).json()["threads"]
        )

        # Delete folder -> thread remains with folder_id = None
        del_f = client.delete(f"/v1/folders/{folder_id}", headers=_headers(csrf))
        assert del_f.status_code == 200
        assert (
            client.get(f"/v1/threads/{thread_id}").json()["thread"]["folder_id"] is None
        )

        # Delete thread -> 404 on subsequent GET
        del_t = client.delete(f"/v1/threads/{thread_id}", headers=_headers(csrf))
        assert del_t.status_code == 200
        assert client.get(f"/v1/threads/{thread_id}").status_code == 404


def test_cross_tenant_isolation_returns_404_across_all_chat_routes() -> None:
    """User B cannot list, search, read, update, branch, or delete User A's folders/threads."""
    with _integrated_chat_stack() as (client, _vault_repo, _health):
        csrf_a, reauth_a = _signup_login_and_reauth(client, "tenant-a@example.com")
        _add_key(
            client, csrf=csrf_a, reauth=reauth_a, provider_id="groq", api_key=SENTINEL
        )
        _add_key(
            client,
            csrf=csrf_a,
            reauth=reauth_a,
            provider_id="google-ai-studio",
            api_key="test-google-key-6666",
        )

        folder_a = client.post(
            "/v1/folders",
            json={"name": "Secret Tenant A Folder"},
            headers=_headers(csrf_a),
        ).json()["folder_id"]

        thread_a = client.post(
            "/v1/threads",
            json={"title": "Confidential A Roadmap", "folder_id": folder_a},
            headers=_headers(csrf_a),
        ).json()["thread_id"]

        comp_a = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "thread_id": thread_a,
                "messages": [
                    {"role": "user", "content": "Top secret project quantum banana"}
                ],
            },
            headers=_headers(
                csrf_a,
                {
                    "X-Mock-Provider-Scenarios": json.dumps(
                        {"groq": "mock-ok", "google-ai-studio": "mock-ok"}
                    )
                },
            ),
        )
        assert comp_a.status_code == 200
        msg_a = comp_a.json()["velqora_meta"]["user_message_id"]

        # Switch session to User B
        client.post("/v1/auth/logout", headers=_headers(csrf_a))
        csrf_b, reauth_b = _signup_login_and_reauth(client, "tenant-b@example.com")
        _add_key(
            client,
            csrf=csrf_b,
            reauth=reauth_b,
            provider_id="groq",
            api_key="test-groq-key-7777",
        )
        _add_key(
            client,
            csrf=csrf_b,
            reauth=reauth_b,
            provider_id="google-ai-studio",
            api_key="test-google-key-8888",
        )

        # User B sees zero folders and zero threads (even when searching User A's keywords)
        assert client.get("/v1/folders").json()["folders"] == []
        assert (
            client.get("/v1/threads", params={"q": "quantum"}).json()["threads"] == []
        )
        assert (
            client.get("/v1/threads", params={"q": "Confidential"}).json()["threads"]
            == []
        )

        # Direct access by ID returns 404 across every endpoint
        assert (
            client.patch(
                f"/v1/folders/{folder_a}",
                json={"name": "Hijack"},
                headers=_headers(csrf_b),
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/v1/folders/{folder_a}", headers=_headers(csrf_b)
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/v1/threads",
                json={"title": "Sneaky", "folder_id": folder_a},
                headers=_headers(csrf_b),
            ).status_code
            == 404
        )
        assert client.get(f"/v1/threads/{thread_a}").status_code == 404
        assert (
            client.patch(
                f"/v1/threads/{thread_a}",
                json={"title": "Hijack"},
                headers=_headers(csrf_b),
            ).status_code
            == 404
        )
        assert (
            client.delete(
                f"/v1/threads/{thread_a}", headers=_headers(csrf_b)
            ).status_code
            == 404
        )
        assert (
            client.post(
                f"/v1/threads/{thread_a}/messages/{msg_a}/branch",
                json={"content": "Injected branch"},
                headers=_headers(csrf_b),
            ).status_code
            == 404
        )
        assert (
            client.post(
                "/v1/chat/completions",
                json={
                    "model": "auto",
                    "thread_id": thread_a,
                    "messages": [{"role": "user", "content": "Injected message"}],
                },
                headers=_headers(csrf_b),
            ).status_code
            == 404
        )


def test_inmemory_chat_repo_metadata_sanitization() -> None:
    """Direct unit check ensuring InMemoryChatRepository strips forbidden keys and redacts."""
    import asyncio

    repo = InMemoryChatRepository()

    async def _run() -> None:
        t = await repo.create_thread(user_id="u1", title="Test")
        assert t is not None
        m = await repo.create_message(
            user_id="u1",
            thread_id=t.thread_id,
            role="assistant",
            content="hi",
            metadata_json={
                "api_key": SENTINEL,
                "nested": {"msg": f"leaked {SENTINEL}"},
            },
        )
        assert m is not None
        assert "api_key" not in m.metadata_json
        assert SENTINEL not in json.dumps(m.metadata_json)

    asyncio.run(_run())
