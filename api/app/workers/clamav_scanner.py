"""Asynchronous Redis + ClamAV Quarantine Scanner Worker (Trust Zone 5 boundary)."""

from __future__ import annotations

import asyncio
import json
import logging
import struct
from collections import deque
from dataclasses import dataclass
from typing import Any, Protocol

from ..core.redaction import redact_string
from ..db.media_repository import MediaAssetRecord, MediaRepository
from ..storage.r2_client import R2StorageClient

logger = logging.getLogger("velqora.workers.clamav")

CLAMAV_QUEUE_KEY = "velqora:queue:clamav_scan"

# Standard harmless EICAR antivirus test string (split to avoid static false positives)
EICAR_TEST_SIGNATURE = (
    b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"
)


@dataclass(frozen=True)
class ClamAVScanJob:
    """Queued quarantine scan job (zero file bytes or secrets in Redis queue)."""

    user_id: str
    asset_id: str
    quarantine_key: str
    filename: str
    mime_type: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "user_id": self.user_id,
                "asset_id": self.asset_id,
                "quarantine_key": self.quarantine_key,
                "filename": self.filename,
                "mime_type": self.mime_type,
            }
        )

    @classmethod
    def from_json(cls, raw: str) -> ClamAVScanJob:
        data = json.loads(raw)
        return cls(
            user_id=str(data["user_id"]),
            asset_id=str(data["asset_id"]),
            quarantine_key=str(data["quarantine_key"]),
            filename=str(data["filename"]),
            mime_type=str(data["mime_type"]),
        )


@dataclass(frozen=True)
class ClamAVScanResult:
    """Normalized ClamAV scan verdict."""

    clean: bool
    signature: str | None = None


class ScanQueue(Protocol):
    """Queue contract for asynchronous ClamAV quarantine scan jobs."""

    async def enqueue(self, job: ClamAVScanJob) -> None: ...

    async def dequeue(self) -> ClamAVScanJob | None: ...


class RedisScanQueue:
    """Redis list queue (`velqora:queue:clamav_scan`) for async ClamAV jobs."""

    def __init__(self, redis_client: Any, *, queue_key: str = CLAMAV_QUEUE_KEY) -> None:
        self._redis = redis_client
        self._queue_key = queue_key

    async def enqueue(self, job: ClamAVScanJob) -> None:
        await self._redis.rpush(self._queue_key, job.to_json())

    async def dequeue(self) -> ClamAVScanJob | None:
        raw = await self._redis.lpop(self._queue_key)
        if raw is None:
            return None
        text_val = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        return ClamAVScanJob.from_json(text_val)


class InMemoryScanQueue:
    """Deterministic in-memory scan queue for unit & API tests."""

    def __init__(self) -> None:
        self._items: deque[ClamAVScanJob] = deque()

    def __len__(self) -> int:
        return len(self._items)

    async def enqueue(self, job: ClamAVScanJob) -> None:
        self._items.append(job)

    async def dequeue(self) -> ClamAVScanJob | None:
        if not self._items:
            return None
        return self._items.popleft()


class ClamAVClient(Protocol):
    """Malware scanning client contract (`clamd` TCP/socket or deterministic mock)."""

    async def scan_bytes(self, data: bytes) -> ClamAVScanResult: ...


class ClamdTcpClient:
    """Real `clamd` INSTREAM TCP scanner speaking standard zero-delimited protocol."""

    def __init__(
        self,
        *,
        host: str = "clamav",
        port: int = 3310,
        timeout_seconds: float = 15.0,
        chunk_size: int = 65536,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout_seconds
        self._chunk_size = chunk_size

    async def scan_bytes(self, data: bytes) -> ClamAVScanResult:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self._host, self._port),
            timeout=self._timeout,
        )
        try:
            writer.write(b"zINSTREAM\x00")
            for offset in range(0, len(data), self._chunk_size):
                chunk = data[offset : offset + self._chunk_size]
                writer.write(struct.pack("!I", len(chunk)))
                writer.write(chunk)
            writer.write(struct.pack("!I", 0))
            await writer.drain()

            raw_reply = await asyncio.wait_for(reader.read(4096), timeout=self._timeout)
            reply = raw_reply.rstrip(b"\x00").decode("utf-8", errors="replace").strip()
            if reply.endswith("OK"):
                return ClamAVScanResult(clean=True, signature=None)
            if "FOUND" in reply:
                sig = reply.replace("stream:", "").replace("FOUND", "").strip()
                return ClamAVScanResult(clean=False, signature=sig or "Malware.Found")
            raise RuntimeError(f"Unexpected clamd response: {redact_string(reply)}")
        finally:
            writer.close()
            await writer.wait_closed()


class MockClamAVClient:
    """Deterministic ClamAV double recognizing EICAR test signature as infected."""

    async def scan_bytes(self, data: bytes) -> ClamAVScanResult:
        if EICAR_TEST_SIGNATURE in data:
            return ClamAVScanResult(clean=False, signature="Eicar-Signature")
        return ClamAVScanResult(clean=True, signature=None)


class ClamAVScannerWorker:
    """Processes quarantined R2 uploads: promotes clean files or immediately deletes malware."""

    def __init__(
        self,
        *,
        repo: MediaRepository,
        storage: R2StorageClient,
        queue: ScanQueue,
        clamav: ClamAVClient,
    ) -> None:
        self._repo = repo
        self._storage = storage
        self._queue = queue
        self._clamav = clamav

    async def process_job(self, job: ClamAVScanJob) -> MediaAssetRecord | None:
        """Scan a single quarantined upload and promote or delete + audit-log."""
        asset = await self._repo.get_asset(user_id=job.user_id, asset_id=job.asset_id)
        if asset is None or asset.scan_status == "deleted":
            return asset

        raw = await self._storage.get_object_bytes(object_key=job.quarantine_key)
        if raw is None:
            logger.warning(
                "clamav_scan_missing_object user_id=%s asset_id=%s",
                job.user_id,
                job.asset_id,
            )
            return await self._repo.update_asset_scan(
                user_id=job.user_id,
                asset_id=job.asset_id,
                scan_status="scan_failed",
            )

        try:
            verdict = await self._clamav.scan_bytes(raw)
        except Exception as exc:
            logger.error(
                "clamav_scan_error user_id=%s asset_id=%s error=%s",
                job.user_id,
                job.asset_id,
                exc.__class__.__name__,
            )
            return await self._repo.update_asset_scan(
                user_id=job.user_id,
                asset_id=job.asset_id,
                scan_status="scan_failed",
            )

        if verdict.clean:
            promoted_key = await self._storage.promote_to_private_user_storage(
                user_id=job.user_id,
                asset_id=job.asset_id,
                filename=job.filename,
                quarantine_key=job.quarantine_key,
                content_type=job.mime_type,
            )
            updated = await self._repo.update_asset_scan(
                user_id=job.user_id,
                asset_id=job.asset_id,
                scan_status="clean",
                object_key=promoted_key,
            )
            logger.info(
                "clamav_scan_clean user_id=%s asset_id=%s",
                job.user_id,
                job.asset_id,
            )
            return updated

        # Infected: immediately delete quarantine object, mark infected, and security-audit log
        await self._storage.delete_object(object_key=job.quarantine_key)
        updated = await self._repo.update_asset_scan(
            user_id=job.user_id,
            asset_id=job.asset_id,
            scan_status="infected",
        )
        logger.warning(
            "security_audit event=malware_detected_deleted user_id=%s asset_id=%s signature=%s",
            job.user_id,
            job.asset_id,
            redact_string(verdict.signature or "UNKNOWN"),
        )
        return updated

    async def drain_once(self) -> MediaAssetRecord | None:
        job = await self._queue.dequeue()
        if job is None:
            return None
        return await self.process_job(job)

    async def drain_all(self) -> list[MediaAssetRecord]:
        results: list[MediaAssetRecord] = []
        while True:
            job = await self._queue.dequeue()
            if job is None:
                break
            res = await self.process_job(job)
            if res is not None:
                results.append(res)
        return results
