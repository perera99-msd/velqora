"""Deep Research & Document (RAG) Agent API: Ingestion, pgvector Retrieval & Cited Synthesis."""

from __future__ import annotations

import json
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.media_repository import MediaRepository
from ..db.rag_repository import RagChunkInput, RagChunkMatch, RagRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.registry import ProviderMetadata
from ..gateway.router import UserActiveKey, evaluate_tier1_workspace_gate
from ..rag.embeddings import EmbeddingAndRerankExecutor
from ..rag.parser import DocumentParseError, chunk_document_pages, parse_document_bytes
from ..storage.r2_client import R2StorageClient
from .deps import (
    AuthenticatedSession,
    get_cfg,
    get_chat_executor,
    get_media_repo,
    get_mfa_verified_session,
    get_provider_catalog,
    get_r2_storage,
    get_rag_embedder,
    get_rag_repo,
    get_repo,
)

router = APIRouter(prefix="/v1/agents/research", tags=["Deep Research & RAG Agent (Zone 3)"])

ALLOWED_DOC_MIMES = frozenset(
    {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/plain",
        "text/markdown",
    }
)
ALLOWED_DOC_EXTS = (".pdf", ".docx", ".txt", ".md")

SYNTHESIS_SYSTEM_PROMPT = (
    "You are VELQORA's Deep Research & Document Analyst. Answer the user's question strictly "
    "using the numbered source excerpts provided below. Cite every factual claim inline using "
    "square brackets such as [1], [2] matching the exact source numbers. Never invent facts "
    "not supported by the excerpts."
)

COMPARE_SYSTEM_PROMPT = (
    "You are VELQORA's Multi-Document Research Comparator. Compare and contrast the numbered "
    "source excerpts across the distinct documents, citing inline with [1], [2], etc., and "
    "highlighting agreements, differences, and page-grounded evidence."
)


class RagDocumentIngestRequest(BaseModel):
    asset_id: str = Field(min_length=1, max_length=64)
    thread_id: str | None = None
    title: str | None = Field(default=None, max_length=255)
    privacy_shield: bool = False


class RagQueryRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] | None = None
    mode: Literal["synthesis", "compare"] = "synthesis"
    top_k: int = Field(default=6, ge=1, le=20)
    privacy_shield: bool = False
    allow_paid_escalation: bool = False


def _req_id(x_request_id: str | None) -> str:
    return redact_string(x_request_id) if x_request_id else str(uuid.uuid4())


def _parse_mock_scenarios(
    cfg: GatewaySettings,
    header_value: str | None,
) -> dict[str, str] | None:
    if cfg.app_env not in {"local", "test"} or not header_value:
        return None
    try:
        parsed = json.loads(header_value)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    return {str(k): str(v) for k, v in parsed.items()}


async def _load_keys_and_check_gate(
    *,
    user_id: str,
    repo: AuthRepository,
    catalog: dict[str, ProviderMetadata],
    req_id: str,
) -> tuple[list[UserActiveKey], JSONResponse | None]:
    rows = await repo.list_key_metadata(user_id)
    keys = [
        UserActiveKey(key_id=r.key_id, provider_id=r.provider_id, status=r.status) for r in rows
    ]
    gate = evaluate_tier1_workspace_gate(keys, catalog)
    if not gate.allowed:
        return keys, JSONResponse(
            status_code=403,
            content={
                "error": {
                    "code": "onboarding_incomplete",
                    "message": (
                        "Connect at least 2 of 3 Mandatory Starter (Tier 1) provider keys "
                        "to unlock the Deep Research Agent."
                    ),
                    "required_tier1_keys": gate.required_tier1_count,
                    "active_tier1_keys": gate.active_tier1_count,
                    "request_id": req_id,
                }
            },
        )
    return keys, None


def _build_comparison_matrix(
    *,
    query: str,
    citations: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Build structured multi-document comparison matrix when >= 2 documents are cited."""
    by_doc: dict[str, list[dict[str, Any]]] = {}
    for cit in citations:
        by_doc.setdefault(str(cit["document_id"]), []).append(cit)
    if len(by_doc) < 2:
        return None

    doc_entries: list[dict[str, Any]] = []
    for doc_id, doc_cits in by_doc.items():
        pages = sorted({int(c["page_number"]) for c in doc_cits})
        doc_entries.append(
            {
                "document_id": doc_id,
                "document_title": str(doc_cits[0]["document_title"]),
                "matched_pages": pages,
                "citation_indices": [int(c["citation_index"]) for c in doc_cits],
                "key_excerpt": str(doc_cits[0]["excerpt"]),
            }
        )
    return {
        "query": redact_string(query),
        "document_count": len(doc_entries),
        "documents": doc_entries,
    }


def _build_grounded_fallback_answer(
    *,
    query: str,
    mode: Literal["synthesis", "compare"],
    citations: list[dict[str, Any]],
) -> str:
    """Ensure deterministic cited prose when mock LLM returns generic completion text."""
    lines: list[str] = []
    if mode == "compare":
        lines.append(f"Multi-document comparison for '{redact_string(query)}':")
    else:
        lines.append(f"Grounded research synthesis for '{redact_string(query)}':")
    for cit in citations:
        idx = cit["citation_index"]
        title = cit["document_title"]
        page = cit["page_number"]
        excerpt = cit["excerpt"]
        lines.append(f"- [{idx}] {title} (p. {page}): {excerpt}")
    return "\n".join(lines)


@router.post("/documents", status_code=201)
async def ingest_research_document(
    body: RagDocumentIngestRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    rag_repo: Annotated[RagRepository, Depends(get_rag_repo)],
    r2_storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    embedder: Annotated[EmbeddingAndRerankExecutor, Depends(get_rag_embedder)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Ingest a ClamAV-clean uploaded PDF/DOCX/TXT asset into tenant-isolated pgvector chunks."""
    req_id = _req_id(x_request_id)
    user_keys, gate_err = await _load_keys_and_check_gate(
        user_id=auth.user.user_id,
        repo=repo,
        catalog=catalog,
        req_id=req_id,
    )
    if gate_err is not None:
        return gate_err

    # Invariant #3: Quarantined Input Gate — verify user_id ownership + scan_status == "clean"
    # BEFORE ever reading object bytes from R2!
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=body.asset_id)
    if asset is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "ASSET_NOT_FOUND",
                    "message": "Uploaded document asset not found",
                    "request_id": req_id,
                }
            },
        )
    if asset.scan_status == "pending_scan":
        return JSONResponse(
            status_code=409,
            content={
                "error": {
                    "code": "SCAN_PENDING",
                    "message": "Document upload is still pending ClamAV malware verification",
                    "scan_status": asset.scan_status,
                    "request_id": req_id,
                }
            },
        )
    if asset.scan_status == "deleted":
        return JSONResponse(
            status_code=410,
            content={
                "error": {
                    "code": "ASSET_DELETED",
                    "message": "Document asset has been deleted",
                    "request_id": req_id,
                }
            },
        )
    if asset.scan_status != "clean":
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "ASSET_QUARANTINED",
                    "message": "Document failed malware verification and cannot be indexed",
                    "scan_status": asset.scan_status,
                    "request_id": req_id,
                }
            },
        )

    mime_low = asset.mime_type.strip().lower()
    fname_low = asset.original_filename.strip().lower()
    if mime_low not in ALLOWED_DOC_MIMES and not fname_low.endswith(ALLOWED_DOC_EXTS):
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "UNSUPPORTED_DOCUMENT_FORMAT",
                    "message": "Deep Research ingestion supports PDF, DOCX, and TXT/Markdown files",
                    "request_id": req_id,
                }
            },
        )

    raw_bytes = await r2_storage.get_object_bytes(object_key=asset.object_key)
    if raw_bytes is None:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "DOCUMENT_OBJECT_MISSING",
                    "message": "Document bytes are unavailable in private storage",
                    "request_id": req_id,
                }
            },
        )

    try:
        pages = parse_document_bytes(
            filename=asset.original_filename,
            mime_type=asset.mime_type,
            data=raw_bytes,
        )
        chunks = chunk_document_pages(pages, target_tokens=500, overlap_tokens=80)
    except DocumentParseError as exc:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "DOCUMENT_PARSE_ERROR",
                    "message": redact_string(str(exc)),
                    "request_id": req_id,
                }
            },
        )

    if not chunks:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "EMPTY_DOCUMENT",
                    "message": "No indexable text chunks could be extracted from the document",
                    "request_id": req_id,
                }
            },
        )

    try:
        emb_res = await embedder.embed_texts(
            user_id=auth.user.user_id,
            texts=[c.content for c in chunks],
            active_keys=user_keys,
            request_id=req_id,
            privacy_shield=body.privacy_shield,
            mock_scenarios=_parse_mock_scenarios(cfg, x_mock_provider_scenarios),
        )
    except ChatExecutionExhaustedError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                }
            },
        )

    chunk_inputs = [
        RagChunkInput(
            chunk_index=ch.chunk_index,
            page_number=ch.page_number,
            section_heading=ch.section_heading,
            content=ch.content,
            token_estimate=ch.token_estimate,
            embedding=vec,
            metadata_json={"source_filename": asset.original_filename},
        )
        for ch, vec in zip(chunks, emb_res.vectors, strict=True)
    ]

    doc_id = str(uuid.uuid4())
    title = body.title.strip() if body.title and body.title.strip() else asset.original_filename
    doc = await rag_repo.create_document_with_chunks(
        document_id=doc_id,
        user_id=auth.user.user_id,
        asset_id=asset.asset_id,
        thread_id=body.thread_id or asset.thread_id,
        title=title,
        mime_type=asset.mime_type,
        page_count=len(pages),
        embedding_provider=emb_res.provider_id,
        embedding_model=emb_res.model_id,
        chunks=chunk_inputs,
    )
    return JSONResponse(status_code=201, content=doc.to_public_dict())


@router.get("/documents")
async def list_research_documents(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    rag_repo: Annotated[RagRepository, Depends(get_rag_repo)],
) -> JSONResponse:
    """List indexed RAG documents owned by the authenticated user."""
    docs = await rag_repo.list_documents(user_id=auth.user.user_id)
    return JSONResponse(
        status_code=200,
        content={
            "documents": [d.to_public_dict() for d in docs],
            "total": len(docs),
        },
    )


@router.delete("/documents/{document_id}")
async def delete_research_document(
    document_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    rag_repo: Annotated[RagRepository, Depends(get_rag_repo)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Delete an owned RAG document and cascade-delete its pgvector chunks (`404` cross-tenant)."""
    req_id = _req_id(x_request_id)
    deleted = await rag_repo.delete_document(user_id=auth.user.user_id, document_id=document_id)
    if not deleted:
        return JSONResponse(
            status_code=404,
            content={
                "error": {
                    "code": "DOCUMENT_NOT_FOUND",
                    "message": "Research document not found",
                    "request_id": req_id,
                }
            },
        )
    return JSONResponse(status_code=200, content={"document_id": document_id, "deleted": True})


@router.post("/query")
async def query_research_documents(
    body: RagQueryRequest,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    repo: Annotated[AuthRepository, Depends(get_repo)],
    rag_repo: Annotated[RagRepository, Depends(get_rag_repo)],
    catalog: Annotated[dict[str, ProviderMetadata], Depends(get_provider_catalog)],
    embedder: Annotated[EmbeddingAndRerankExecutor, Depends(get_rag_embedder)],
    chat_executor: Annotated[ChatGatewayExecutor, Depends(get_chat_executor)],
    x_request_id: Annotated[str | None, Header()] = None,
    x_mock_provider_scenarios: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """Retrieve tenant-isolated pgvector chunks, rerank, and return page-cited synthesis/compare."""
    req_id = _req_id(x_request_id)
    user_keys, gate_err = await _load_keys_and_check_gate(
        user_id=auth.user.user_id,
        repo=repo,
        catalog=catalog,
        req_id=req_id,
    )
    if gate_err is not None:
        return gate_err

    # Enforce strict tenant ownership if explicit document_ids filter is provided
    if body.document_ids is not None:
        for did in body.document_ids:
            owned = await rag_repo.get_document(user_id=auth.user.user_id, document_id=did)
            if owned is None:
                return JSONResponse(
                    status_code=404,
                    content={
                        "error": {
                            "code": "DOCUMENT_NOT_FOUND",
                            "message": "One or more requested documents were not found",
                            "request_id": req_id,
                        }
                    },
                )

    scenarios = _parse_mock_scenarios(cfg, x_mock_provider_scenarios)
    try:
        q_emb = await embedder.embed_texts(
            user_id=auth.user.user_id,
            texts=[body.query.strip()],
            active_keys=user_keys,
            request_id=req_id,
            privacy_shield=body.privacy_shield,
            mock_scenarios=scenarios,
        )
    except ChatExecutionExhaustedError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                }
            },
        )

    raw_matches = await rag_repo.search_chunks(
        user_id=auth.user.user_id,
        query_embedding=q_emb.vectors[0],
        document_ids=body.document_ids,
        top_k=min(30, body.top_k * 2),
    )

    failover_events = [ev.to_dict() for ev in q_emb.failover_events]
    if not raw_matches:
        return JSONResponse(
            status_code=200,
            content={
                "answer": (
                    "No matching passages were found in your indexed documents. "
                    "Upload and index a PDF, DOCX, or TXT file first."
                ),
                "mode": body.mode,
                "citations": [],
                "comparison_matrix": None,
                "routing_meta": {
                    "embedding_provider": q_emb.provider_id,
                    "embedding_model": q_emb.model_id,
                    "rerank_provider": None,
                    "rerank_model": None,
                    "synthesis_provider": None,
                    "synthesis_model": None,
                    "provider_terms": None,
                    "failover_events": failover_events,
                },
            },
        )

    rerank_res = await embedder.rerank_documents(
        user_id=auth.user.user_id,
        query=body.query.strip(),
        documents=[m.content for m in raw_matches],
        top_n=body.top_k,
        active_keys=user_keys,
        request_id=req_id,
        privacy_shield=body.privacy_shield,
        mock_scenarios=scenarios,
    )
    failover_events.extend(ev.to_dict() for ev in rerank_res.failover_events)

    selected: list[RagChunkMatch] = []
    if rerank_res.provider_id is not None and rerank_res.ordered_indices:
        for idx, _score in rerank_res.ordered_indices[: body.top_k]:
            selected.append(raw_matches[idx])
    else:
        selected = raw_matches[: body.top_k]

    citations: list[dict[str, Any]] = []
    context_blocks: list[str] = []
    for c_idx, match in enumerate(selected, start=1):
        excerpt = redact_string(match.content[:320].strip())
        citations.append(
            {
                "citation_index": c_idx,
                "document_id": match.document_id,
                "document_title": match.document_title,
                "page_number": match.page_number,
                "section_heading": match.section_heading,
                "excerpt": excerpt,
                "similarity_score": round(float(match.similarity_score), 4),
            }
        )
        heading_part = f" | Section: {match.section_heading}" if match.section_heading else ""
        context_blocks.append(
            f"[{c_idx}] Document: {match.document_title} (Page {match.page_number}{heading_part})\n"
            f"{match.content}"
        )

    system_prompt = COMPARE_SYSTEM_PROMPT if body.mode == "compare" else SYNTHESIS_SYSTEM_PROMPT
    user_prompt = f"Question: {body.query.strip()}\n\nSource Excerpts:\n" + "\n\n".join(
        context_blocks
    )

    try:
        synth_res = await chat_executor.execute_completion(
            user_id=auth.user.user_id,
            user_keys=user_keys,
            model="auto",
            messages=[
                ChatMessage(role="system", content=system_prompt),
                ChatMessage(role="user", content=user_prompt),
            ],
            agent_mode="deep_research",
            privacy_shield=body.privacy_shield,
            allow_paid_escalation=body.allow_paid_escalation,
            temperature=0.2,
            max_tokens=1000,
            request_id=req_id,
            mock_scenarios=scenarios,
        )
    except ChatExecutionExhaustedError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": req_id,
                }
            },
        )

    raw_answer = synth_res.completion.content.strip()
    if not raw_answer or raw_answer.startswith("VELQORA mock "):
        answer_text = _build_grounded_fallback_answer(
            query=body.query.strip(),
            mode=body.mode,
            citations=citations,
        )
    else:
        answer_text = redact_string(raw_answer)

    comparison_matrix = (
        _build_comparison_matrix(query=body.query.strip(), citations=citations)
        if body.mode == "compare"
        else None
    )
    failover_events.extend(ev.to_dict() for ev in synth_res.meta.failover_events)

    return JSONResponse(
        status_code=200,
        content={
            "answer": answer_text,
            "mode": body.mode,
            "citations": citations,
            "comparison_matrix": comparison_matrix,
            "routing_meta": {
                "embedding_provider": q_emb.provider_id,
                "embedding_model": q_emb.model_id,
                "rerank_provider": rerank_res.provider_id,
                "rerank_model": rerank_res.model_id,
                "synthesis_provider": synth_res.meta.provider_id,
                "synthesis_model": synth_res.meta.model_id,
                "provider_terms": synth_res.meta.provider_terms,
                "failover_events": failover_events,
            },
        },
    )
