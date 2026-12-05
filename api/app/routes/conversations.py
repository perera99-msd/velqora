"""Tenant-isolated Chat Folders, Threads, Branching & Search Endpoints (Zone 3)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from ..db.chat_repository import ChatRepository, build_branch_groups
from .deps import AuthenticatedSession, get_chat_repo, get_mfa_verified_session

router = APIRouter(tags=["Chat History & Folders (Zone 3)"])


class ChatFolderCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    sort_order: int = 0


class ChatFolderUpdateBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sort_order: int | None = None


class ChatThreadCreateBody(BaseModel):
    agent_mode: str = Field(default="general", min_length=1, max_length=64)
    title: str = Field(default="New Chat", min_length=1, max_length=255)
    folder_id: str | None = None


class ChatThreadUpdateBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    folder_id: str | None = None
    pinned: bool | None = None
    archived: bool | None = None


class ChatMessageBranchBody(BaseModel):
    content: str = Field(min_length=1)
    role: Literal["system", "user", "assistant", "tool"] | None = None
    metadata_json: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Chat Folders CRUD
# ---------------------------------------------------------------------------
@router.get("/v1/folders")
async def list_folders(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    folders = await chat_repo.list_folders(auth.user.user_id)
    return {"folders": [f.to_dict() for f in folders]}


@router.post("/v1/folders", status_code=status.HTTP_201_CREATED)
async def create_folder(
    body: ChatFolderCreateBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    folder = await chat_repo.create_folder(
        user_id=auth.user.user_id,
        name=body.name,
        sort_order=body.sort_order,
    )
    return folder.to_dict()


@router.patch("/v1/folders/{folder_id}")
async def update_folder(
    folder_id: str,
    body: ChatFolderUpdateBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    updated = await chat_repo.update_folder(
        user_id=auth.user.user_id,
        folder_id=folder_id,
        name=body.name,
        sort_order=body.sort_order,
    )
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    return updated.to_dict()


@router.delete("/v1/folders/{folder_id}")
async def delete_folder(
    folder_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    deleted = await chat_repo.delete_folder(user_id=auth.user.user_id, folder_id=folder_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    return {"folder_id": folder_id, "deleted": True}


# ---------------------------------------------------------------------------
# Chat Threads CRUD, Search & Branching
# ---------------------------------------------------------------------------
@router.get("/v1/threads")
async def list_threads(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
    folder_id: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_archived: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    threads, total = await chat_repo.list_threads(
        user_id=auth.user.user_id,
        folder_id=folder_id,
        q=q,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return {
        "threads": [t.to_dict() for t in threads],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/v1/threads", status_code=status.HTTP_201_CREATED)
async def create_thread(
    body: ChatThreadCreateBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    thread = await chat_repo.create_thread(
        user_id=auth.user.user_id,
        title=body.title,
        agent_mode=body.agent_mode,
        folder_id=body.folder_id,
    )
    if thread is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Folder not found")
    return thread.to_dict()


@router.get("/v1/threads/{thread_id}")
async def get_thread_detail(
    thread_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    thread = await chat_repo.get_thread(user_id=auth.user.user_id, thread_id=thread_id)
    if thread is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    messages = await chat_repo.list_messages(user_id=auth.user.user_id, thread_id=thread_id)
    return {
        "thread": thread.to_dict(),
        "messages": [m.to_dict() for m in messages],
        "branch_groups": build_branch_groups(messages),
    }


@router.patch("/v1/threads/{thread_id}")
async def update_thread(
    thread_id: str,
    body: ChatThreadUpdateBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    folder_id_set = "folder_id" in body.model_fields_set
    updated = await chat_repo.update_thread(
        user_id=auth.user.user_id,
        thread_id=thread_id,
        title=body.title,
        folder_id_set=folder_id_set,
        folder_id=body.folder_id,
        pinned=body.pinned,
        archived=body.archived,
    )
    if updated is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread or folder not found",
        )
    return updated.to_dict()


@router.delete("/v1/threads/{thread_id}")
async def delete_thread(
    thread_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    deleted = await chat_repo.delete_thread(user_id=auth.user.user_id, thread_id=thread_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thread not found")
    return {"thread_id": thread_id, "deleted": True}


@router.post(
    "/v1/threads/{thread_id}/messages/{message_id}/branch",
    status_code=status.HTTP_201_CREATED,
)
async def create_message_branch(
    thread_id: str,
    message_id: str,
    body: ChatMessageBranchBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    chat_repo: Annotated[ChatRepository, Depends(get_chat_repo)],
) -> dict[str, Any]:
    branched = await chat_repo.create_branch_message(
        user_id=auth.user.user_id,
        thread_id=thread_id,
        target_message_id=message_id,
        content=body.content,
        role=body.role,
        metadata_json=body.metadata_json,
    )
    if branched is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread or message not found",
        )
    return branched.to_dict()
