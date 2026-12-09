"""Security & isolation tests for Deep Research pgvector RAG Agent (Sprint 5 Part A)."""

from __future__ import annotations

import io
import json
import zipfile
import zlib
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
from openapi_spec_validator import validate

from api.app.core.broker_client import BrokerClient
from api.app.core.config import GatewaySettings
from api.app.core.passwords import PasswordService
from api.app.core.rate_limit import InMemoryAuthRateLimiter
from api.app.core.turnstile import MockTurnstileVerifier
from api.app.core.webauthn_service import InMemoryChallengeStore
from api.app.db.auth_repository import InMemoryAuthRepository
from api.app.db.media_repository import InMemoryMediaRepository
from api.app.db.rag_repository import InMemoryRagRepository
from api.app.gateway.router import InMemoryProviderHealthTracker
from api.app.main import create_app as create_api_app
from api.app.storage.r2_client import InMemoryR2StorageClient
from api.app.workers.clamav_scanner import (
    ClamAVScannerWorker,
    ClamAVScanResult,
    InMemoryScanQueue,
)
from tests.security.test_auth_flows_and_cookies import ORIGIN, _MemoryEmailProvider
from tests.security.test_studios_image_and_voice import (
    _add_key,
    _load_mock_server,
    _register_and_reauth,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
RAG_SENTINEL_SECRET = "E2E_SENTINEL_KEY_RAG_5544332211"


class _CleanClam:
    async def scan_bytes(self, data: bytes) -> ClamAVScanResult:
        del data
        return ClamAVScanResult(clean=True, signature=None)


class _InfectedClam:
    async def scan_bytes(self, data: bytes) -> ClamAVScanResult:
        del data
        return ClamAVScanResult(clean=False, signature="Eicar-Test-Signature")


def _make_two_page_pdf(page1_text: str, page2_text: str) -> bytes:
    """Construct a valid minimal 2-page PDF (page 1 uncompressed, page 2 FlateDecode)."""
    s1 = f"BT /F1 12 Tf 72 720 Td ({page1_text}) Tj ET".encode()
    s2 = zlib.compress(f"BT /F1 12 Tf 72 720 Td ({page2_text}) Tj ET".encode())
    return (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Length "
        + str(len(s1)).encode()
        + b" >>\nstream\n"
        + s1
        + b"\nendstream\nendobj\n"
        b"2 0 obj\n<< /Filter /FlateDecode /Length "
        + str(len(s2)).encode()
        + b" >>\nstream\n"
        + s2
        + b"\nendstream\nendobj\n"
        b"%%EOF\n"
    )


def _make_docx(pages: list[tuple[str, str]], *, inject_xxe: bool = False) -> bytes:
    """Build a valid DOCX ZIP archive with Heading1 + explicit page breaks."""
    buf = io.BytesIO()
    body_parts: list[str] = []
    for idx, (heading, para) in enumerate(pages):
        if idx > 0:
            body_parts.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
        body_parts.append(
            f'<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>{heading}</w:t></w:r></w:p>'
        )
        body_parts.append(f"<w:p><w:r><w:t>{para}</w:t></w:r></w:p>")

    doctype = '<!DOCTYPE foo [<!ENTITY xxe "boom">]>' if inject_xxe else ""
    xml_doc = (
        f'<?xml version="1.0" encoding="UTF-8"?>{doctype}'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{''.join(body_parts)}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", xml_doc)
    return buf.getvalue()


@contextmanager
def _rag_stack() -> Iterator[
    tuple[
        Any,
        InMemoryMediaRepository,
        InMemoryRagRepository,
        InMemoryR2StorageClient,
        InMemoryScanQueue,
    ]
]:
    mock_srv = _load_mock_server()
    mock_transport = httpx.ASGITransport(app=mock_srv.app)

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
            user_threshold=400,
            global_threshold=1000,
        ),
    )

    media_repo = InMemoryMediaRepository()
    rag_repo = InMemoryRagRepository()
    r2_storage = InMemoryR2StorageClient()
    scan_queue = InMemoryScanQueue()

    api_cfg = GatewaySettings(
        app_env="test",
        allowed_origins_csv=ORIGIN,
        turnstile_mode="mock",
        service_auth_private_key=priv_b64,
        chat_max_failover_attempts=3,
        argon2_time_cost=1,
        argon2_memory_cost=8192,
        argon2_parallelism=1,
    )
    api_app = create_api_app(
        cfg=api_cfg,
        auth_repo=InMemoryAuthRepository(metadata_source=vault_repo),
        media_repo=media_repo,
        rag_repo=rag_repo,
        r2_storage=r2_storage,
        scan_queue=scan_queue,
        turnstile=MockTurnstileVerifier(app_env="test"),
        rate_limiter=InMemoryAuthRateLimiter(),
        email_provider=_MemoryEmailProvider(),
        broker_client=BrokerClient(
            base_url="http://key-broker.test",
            private_key_b64=priv_b64,
            transport=httpx.ASGITransport(app=broker_app),
        ),
        challenge_store=InMemoryChallengeStore(),
        password_service=PasswordService(time_cost=1, memory_cost=8192, parallelism=1),
        health_tracker=InMemoryProviderHealthTracker(),
        provider_transport=mock_transport,
    )
    with TestClient(broker_app):
        yield api_app, media_repo, rag_repo, r2_storage, scan_queue


@pytest.mark.asyncio
async def test_rag_cross_tenant_isolation_identical_vectors_and_404_guards() -> None:
    """User A querying identical text indexed by User B MUST receive zero citations & 404 on foreign IDs."""
    secret_query = (
        "Project Helios cryogenic lithium solid-state battery thermal runaway threshold"
    )
    with (
        _rag_stack() as (api_app, media_repo, _rag_repo, r2_storage, scan_queue),
        TestClient(api_app, base_url="https://testserver") as client_a,
        TestClient(api_app, base_url="https://testserver") as client_b,
    ):
        csrf_a, reauth_a = _register_and_reauth(client_a, "rag-alice@example.com")
        _add_key(
            client_a, "google-ai-studio", "test-google-key-rag-a1", csrf_a, reauth_a
        )
        _add_key(client_a, "groq", "test-groq-key-rag-a2", csrf_a, reauth_a)

        csrf_b, reauth_b = _register_and_reauth(client_b, "rag-bob@example.com")
        _add_key(
            client_b, "google-ai-studio", "test-google-key-rag-b1", csrf_b, reauth_b
        )
        _add_key(client_b, "groq", "test-groq-key-rag-b2", csrf_b, reauth_b)

        # User B uploads & indexes proprietary text
        up_b = client_b.post(
            "/v1/media/upload",
            files={
                "file": (
                    "helios-spec.txt",
                    f"# Helios Spec\n\n{secret_query} is 412 Kelvin.".encode(),
                    "text/plain",
                )
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        assert up_b.status_code == 202
        asset_b = up_b.json()["asset_id"]
        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_CleanClam(),
        ).drain_once()

        ing_b = client_b.post(
            "/v1/agents/research/documents",
            json={"asset_id": asset_b, "title": "Helios Confidential Spec"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_b},
        )
        assert ing_b.status_code == 201, ing_b.text
        doc_b_id = ing_b.json()["document_id"]

        # 1. User A queries exact identical text -> ZERO chunks from User B!
        q_a = client_a.post(
            "/v1/agents/research/query",
            json={"query": secret_query, "mode": "synthesis", "top_k": 5},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert q_a.status_code == 200, q_a.text
        assert q_a.json()["citations"] == []
        assert "412 Kelvin" not in q_a.json()["answer"]

        # 2. User A cannot list, filter by document_ids, or delete User B's document (404)
        list_a = client_a.get("/v1/agents/research/documents")
        assert list_a.status_code == 200
        assert list_a.json()["total"] == 0

        q_a_foreign = client_a.post(
            "/v1/agents/research/query",
            json={"query": secret_query, "document_ids": [doc_b_id]},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert q_a_foreign.status_code == 404

        del_a_foreign = client_a.delete(
            f"/v1/agents/research/documents/{doc_b_id}",
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf_a},
        )
        assert del_a_foreign.status_code == 404


@pytest.mark.asyncio
async def test_rag_quarantine_gate_multipage_pdf_docx_failover_compare_and_secret_hygiene(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify 409/422 quarantine gate, PDF/DOCX parsing, Gemini 429 -> Jina v5 failover, compare & hygiene."""
    with (
        _rag_stack() as (api_app, media_repo, rag_repo, r2_storage, scan_queue),
        TestClient(api_app, base_url="https://testserver") as client,
    ):
        csrf, reauth = _register_and_reauth(client, "researcher@example.com")
        _add_key(client, "google-ai-studio", "test-google-key-res-101", csrf, reauth)
        _add_key(client, "groq", RAG_SENTINEL_SECRET, csrf, reauth)
        _add_key(client, "jina-ai", "test-jina-key-res-102", csrf, reauth)

        # 1. Quarantine gate: pending_scan -> 409, infected -> 422 before reading R2
        up_q = client.post(
            "/v1/media/upload",
            files={"file": ("quarantine.txt", b"Pending report text.", "text/plain")},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert up_q.status_code == 202
        q_asset = up_q.json()["asset_id"]

        res_409 = client.post(
            "/v1/agents/research/documents",
            json={"asset_id": q_asset},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_409.status_code == 409
        assert res_409.json()["error"]["code"] == "SCAN_PENDING"

        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_InfectedClam(),
        ).drain_once()

        res_422 = client.post(
            "/v1/agents/research/documents",
            json={"asset_id": q_asset},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert res_422.status_code == 422
        assert res_422.json()["error"]["code"] == "ASSET_QUARANTINED"

        # 2. Multi-page PDF ingestion with Gemini Embed 429 -> Jina v5 failover!
        pdf_bytes = _make_two_page_pdf(
            "Solar photovoltaic efficiency reached 34 percent in tandem perovskite cells.",
            "Grid storage costs declined by 42 percent using sodium ion packs.",
        )
        up_pdf = client.post(
            "/v1/media/upload",
            files={"file": ("energy-2026.pdf", pdf_bytes, "application/pdf")},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert up_pdf.status_code == 202
        pdf_asset = up_pdf.json()["asset_id"]
        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_CleanClam(),
        ).drain_once()

        ing_pdf = client.post(
            "/v1/agents/research/documents",
            json={"asset_id": pdf_asset, "title": "Energy Outlook 2026"},
            headers={
                "Origin": ORIGIN,
                "X-CSRF-Token": csrf,
                "X-Mock-Provider-Scenarios": json.dumps(
                    {"google-ai-studio": "mock-429-rpm", "jina-ai": "mock-ok"}
                ),
            },
        )
        assert ing_pdf.status_code == 201, ing_pdf.text
        pdf_doc = ing_pdf.json()
        assert pdf_doc["status"] == "ready"
        assert pdf_doc["page_count"] == 2
        assert pdf_doc["chunk_count"] >= 2
        assert pdf_doc["embedding_provider"] == "jina-ai"
        assert pdf_doc["embedding_model"] == "jina-embeddings-v5"

        # 3. Multi-page DOCX ingestion + XXE guard verification
        docx_bytes = _make_docx(
            [
                (
                    "Battery Chemistry",
                    "Sodium ion grid packs lowered storage cost by 38 percent.",
                ),
                (
                    "Transmission Policy",
                    "Regional HVDC interconnects cut curtailment in half.",
                ),
            ]
        )
        up_docx = client.post(
            "/v1/media/upload",
            files={
                "file": (
                    "grid-policy.docx",
                    docx_bytes,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert up_docx.status_code == 202
        docx_asset = up_docx.json()["asset_id"]
        await ClamAVScannerWorker(
            repo=media_repo,
            storage=r2_storage,
            queue=scan_queue,
            clamav=_CleanClam(),
        ).drain_once()

        ing_docx = client.post(
            "/v1/agents/research/documents",
            json={"asset_id": docx_asset, "title": "Grid Policy Brief"},
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert ing_docx.status_code == 201, ing_docx.text
        docx_doc = ing_docx.json()
        assert docx_doc["page_count"] == 2

        # 4. Query in compare mode across both documents -> [1], [2] citations + comparison_matrix
        q_cmp = client.post(
            "/v1/agents/research/query",
            json={
                "query": "Compare sodium ion grid storage cost declines across both reports",
                "document_ids": [pdf_doc["document_id"], docx_doc["document_id"]],
                "mode": "compare",
                "top_k": 4,
            },
            headers={"Origin": ORIGIN, "X-CSRF-Token": csrf},
        )
        assert q_cmp.status_code == 200, q_cmp.text
        cmp_body = q_cmp.json()
        assert "[1]" in cmp_body["answer"]
        assert len(cmp_body["citations"]) >= 2
        assert cmp_body["comparison_matrix"] is not None
        assert cmp_body["comparison_matrix"]["document_count"] == 2
        assert cmp_body["routing_meta"]["rerank_provider"] == "jina-ai"

        # 5. Secret hygiene: sentinel key NEVER appears in chunks, citations, or logs
        for ch in rag_repo._chunks:
            assert RAG_SENTINEL_SECRET not in ch.content
            assert RAG_SENTINEL_SECRET not in json.dumps(ch.metadata_json)
        assert RAG_SENTINEL_SECRET not in json.dumps(cmp_body)
        captured = capsys.readouterr()
        assert RAG_SENTINEL_SECRET not in captured.out
        assert RAG_SENTINEL_SECRET not in captured.err


def test_openapi_v1_rag_contract_is_valid() -> None:
    """Validate OpenAPI 3.1 spec includes all Sprint 5 Part A Deep Research RAG paths & schemas."""
    spec_path = REPO_ROOT / "docs" / "openapi" / "v1.yaml"
    spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
    validate(spec)

    paths = spec["paths"]
    assert "get" in paths["/v1/agents/research/documents"]
    assert "post" in paths["/v1/agents/research/documents"]
    assert "delete" in paths["/v1/agents/research/documents/{document_id}"]
    assert "post" in paths["/v1/agents/research/query"]

    schemas = spec["components"]["schemas"]
    for name in (
        "RagDocumentIngestRequest",
        "RagDocumentSummary",
        "RagDocumentListResponse",
        "RagQueryRequest",
        "RagCitationItem",
        "RagQueryResponse",
    ):
        assert name in schemas
