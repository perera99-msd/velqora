"""Private R2 Media Upload, Quarantine Status, Signed Download & Report/Takedown Routes."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..core.config import GatewaySettings
from ..db.media_repository import MediaRepository
from ..storage.r2_client import R2StorageClient
from ..storage.validator import (
    MAX_AUDIO_BYTES,
    UploadValidationError,
    validate_upload_bytes,
)
from ..workers.clamav_scanner import ClamAVScanJob, ScanQueue
from .deps import (
    AuthenticatedSession,
    get_cfg,
    get_media_repo,
    get_mfa_verified_session,
    get_r2_storage,
    get_scan_queue,
)

logger = logging.getLogger("velqora.api.media")

router = APIRouter(tags=["Media Storage & Quarantine (Zone 3 / Zone 5)"])

StudioType = Literal["upload", "image", "audio_stt", "audio_tts", "video", "storyboard"]


class ContentReportCreateBody(BaseModel):
    reason: Literal["unsafe_content", "copyright", "harmful", "other"]
    notes: str | None = Field(default=None, max_length=1000)
    takedown_immediately: bool = True


@router.post("/v1/media/upload", status_code=status.HTTP_202_ACCEPTED, response_model=None)
async def upload_media(
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    cfg: Annotated[GatewaySettings, Depends(get_cfg)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    scan_queue: Annotated[ScanQueue, Depends(get_scan_queue)],
    file: Annotated[UploadFile, File(...)],
    thread_id: Annotated[str | None, Form()] = None,
    studio_type: Annotated[StudioType, Form()] = "upload",
) -> JSONResponse:
    """Validate magic bytes & size, write to R2 quarantine, and enqueue ClamAV scan."""
    # Bound memory read to max category limit + 1 byte so oversized payloads reject cleanly
    raw_bytes = await file.read(MAX_AUDIO_BYTES + 1)
    try:
        validated = validate_upload_bytes(
            filename=file.filename or "upload.bin",
            declared_mime=file.content_type,
            data=raw_bytes,
        )
    except UploadValidationError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                }
            },
        )

    asset_id = str(uuid.uuid4())
    quarantine_key = await storage.put_quarantine_object(
        user_id=auth.user.user_id,
        asset_id=asset_id,
        filename=validated.filename,
        data=raw_bytes,
        content_type=validated.canonical_mime,
    )

    expires_at = datetime.now(UTC) + timedelta(days=cfg.media_default_ttl_days)
    record = await media_repo.create_asset(
        asset_id=asset_id,
        user_id=auth.user.user_id,
        thread_id=thread_id,
        studio_type=studio_type,
        direction="uploaded",
        object_key=quarantine_key,
        original_filename=validated.filename,
        mime_type=validated.canonical_mime,
        byte_size=validated.byte_size,
        sha256_hex=validated.sha256_hex,
        scan_status="pending_scan",
        expires_at=expires_at,
    )

    await scan_queue.enqueue(
        ClamAVScanJob(
            user_id=auth.user.user_id,
            asset_id=asset_id,
            quarantine_key=quarantine_key,
            filename=validated.filename,
            mime_type=validated.canonical_mime,
        )
    )
    return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=record.to_public_dict())


@router.get("/v1/media/{asset_id}")
async def get_media_asset(
    asset_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
) -> dict[str, Any]:
    """Return tenant-scoped media metadata and ClamAV scan status (404 on cross-tenant)."""
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=asset_id)
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    return asset.to_public_dict()


@router.get("/v1/media/{asset_id}/download-url", response_model=None)
async def get_media_download_url(
    asset_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
    expires_in: Annotated[int, Query(ge=30, le=900)] = 300,
) -> JSONResponse:
    """Issue a short-lived (<= 900s) signed R2 download URL strictly for clean owned assets."""
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=asset_id)
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    if asset.scan_status == "pending_scan":
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "error": {
                    "code": "SCAN_PENDING",
                    "message": "Asset is still in quarantine awaiting ClamAV verification.",
                }
            },
        )
    if asset.scan_status == "deleted":
        return JSONResponse(
            status_code=status.HTTP_410_GONE,
            content={
                "error": {
                    "code": "ASSET_DELETED",
                    "message": "Asset has been deleted or taken down.",
                }
            },
        )
    if asset.scan_status != "clean":
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "error": {
                    "code": "ASSET_BLOCKED",
                    "message": (
                        "Asset cannot be downloaded because it failed malware verification."
                    ),
                }
            },
        )

    url, ttl, expires_at = await storage.generate_presigned_get_url(
        object_key=asset.object_key,
        expires_in=expires_in,
        content_type=asset.mime_type,
    )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "asset_id": asset.asset_id,
            "download_url": url,
            "expires_in_seconds": ttl,
            "expires_at": expires_at.isoformat(),
            "mime_type": asset.mime_type,
            "original_filename": asset.original_filename,
        },
    )


@router.delete("/v1/media/{asset_id}")
async def delete_media_asset(
    asset_id: str,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
) -> dict[str, Any]:
    """Delete an owned media object from private R2 storage and mark deleted."""
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=asset_id)
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    await storage.delete_object(object_key=asset.object_key)
    await media_repo.update_asset_scan(
        user_id=auth.user.user_id,
        asset_id=asset_id,
        scan_status="deleted",
    )
    return {"asset_id": asset_id, "deleted": True}


@router.post("/v1/media/{asset_id}/report", status_code=status.HTTP_201_CREATED)
async def report_media_asset(
    asset_id: str,
    body: ContentReportCreateBody,
    auth: Annotated[AuthenticatedSession, Depends(get_mfa_verified_session)],
    media_repo: Annotated[MediaRepository, Depends(get_media_repo)],
    storage: Annotated[R2StorageClient, Depends(get_r2_storage)],
) -> dict[str, Any]:
    """Record a content moderation report and immediately take down the R2 object if requested."""
    asset = await media_repo.get_asset(user_id=auth.user.user_id, asset_id=asset_id)
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    if body.takedown_immediately:
        await storage.delete_object(object_key=asset.object_key)
        await media_repo.update_asset_scan(
            user_id=auth.user.user_id,
            asset_id=asset_id,
            scan_status="deleted",
        )

    report = await media_repo.create_report(
        user_id=auth.user.user_id,
        asset_id=asset_id,
        reason=body.reason,
        notes=body.notes,
        taken_down=body.takedown_immediately,
    )
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")

    logger.info(
        "security_audit event=content_report_created "
        "user_id=%s asset_id=%s reason=%s taken_down=%s",
        auth.user.user_id,
        asset_id,
        body.reason,
        body.takedown_immediately,
    )
    return report.to_dict()
