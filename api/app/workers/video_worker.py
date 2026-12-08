"""Async Video Studio Redis Queue, Worker, Orphan Sweeper & R2 TTL Cleanup (Zone 3)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from ..core.redaction import redact_string
from ..db.auth_repository import AuthRepository
from ..db.media_repository import MediaRepository
from ..gateway.adapters import ChatMessage
from ..gateway.executor import ChatExecutionExhaustedError, ChatGatewayExecutor
from ..gateway.multimodal import AlibabaTermsRequiredError, MultimodalStudioExecutor
from ..gateway.router import UserActiveKey
from ..storage.r2_client import DEFAULT_SIGNED_URL_TTL_SECONDS, R2StorageClient

logger = logging.getLogger("velqora.workers.video")

VIDEO_JOBS_QUEUE_KEY = "velqora:queue:video_jobs"
VIDEO_JOB_RECORD_PREFIX = "velqora:video_job:"
VIDEO_IDEMPOTENCY_PREFIX = "velqora:video_idem:"
VIDEO_RUNNING_SET_KEY = "velqora:video_jobs:running"

DEFAULT_VIDEO_JOB_RECORD_TTL_SECONDS = 86400 * 7
GENERATED_VIDEO_TTL_DAYS = 7
GENERATED_STORYBOARD_TTL_DAYS = 14

VideoJobStatus = Literal["queued", "running", "succeeded", "failed", "timed_out"]
VideoJobMode = Literal["video", "storyboard"]

STORYBOARD_BREAKDOWN_SYSTEM_PROMPT = (
    "You are VELQORA's 4-frame storyboard director. Break the user's video concept into strictly "
    '4 sequential cinematic shots as a JSON object: {"scenes": ["Shot 1 ...", "Shot 2 ...", '
    '"Shot 3 ...", "Shot 4 ..."]}. Preserve strict safety rules (no NSFW, gore, hate, or harm).'
)


def _hash_idempotency_key(idempotency_key: str) -> str:
    return hashlib.sha256(idempotency_key.strip().encode("utf-8")).hexdigest()


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt


@dataclass
class VideoJobRecord:
    """Zero-secret Redis-persisted async Video Studio job record."""

    job_id: str
    user_id: str
    idempotency_key_hash: str
    status: VideoJobStatus
    mode: VideoJobMode
    progress_pct: int
    prompt: str
    prompt_summary: str
    aspect_ratio: str = "16:9"
    duration_seconds: int = 5
    requested_model: str = "auto"
    thread_id: str | None = None
    privacy_shield: bool = False
    allow_paid_escalation: bool = False
    acknowledge_free_quota_terms: bool = False
    retry_count: int = 0
    max_retries: int = 2
    max_duration_seconds: int = 300
    asset_id: str | None = None
    frame_records: list[dict[str, Any]] = field(default_factory=list)
    provider_id: str | None = None
    model_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    velqora_meta: dict[str, Any] | None = None
    mock_scenarios: dict[str, str] | None = None
    started_at: str | None = None
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    updated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_json(self) -> str:
        payload = asdict(self)
        payload["prompt"] = redact_string(self.prompt)
        payload["prompt_summary"] = redact_string(self.prompt_summary)
        if self.error_message:
            payload["error_message"] = redact_string(self.error_message)
        return json.dumps(payload, separators=(",", ":"))

    @classmethod
    def from_json(cls, raw: str) -> VideoJobRecord:
        data: dict[str, Any] = json.loads(raw)
        return cls(
            job_id=str(data["job_id"]),
            user_id=str(data["user_id"]),
            idempotency_key_hash=str(data["idempotency_key_hash"]),
            status=data["status"],
            mode=data["mode"],
            progress_pct=int(data.get("progress_pct", 0)),
            prompt=redact_string(str(data.get("prompt", ""))),
            prompt_summary=redact_string(str(data.get("prompt_summary", ""))),
            aspect_ratio=str(data.get("aspect_ratio", "16:9")),
            duration_seconds=int(data.get("duration_seconds", 5)),
            requested_model=str(data.get("requested_model", "auto")),
            thread_id=data.get("thread_id"),
            privacy_shield=bool(data.get("privacy_shield", False)),
            allow_paid_escalation=bool(data.get("allow_paid_escalation", False)),
            acknowledge_free_quota_terms=bool(data.get("acknowledge_free_quota_terms", False)),
            retry_count=int(data.get("retry_count", 0)),
            max_retries=int(data.get("max_retries", 2)),
            max_duration_seconds=int(data.get("max_duration_seconds", 300)),
            asset_id=data.get("asset_id"),
            frame_records=list(data.get("frame_records") or []),
            provider_id=data.get("provider_id"),
            model_id=data.get("model_id"),
            error_code=data.get("error_code"),
            error_message=(
                redact_string(str(data["error_message"])) if data.get("error_message") else None
            ),
            velqora_meta=data.get("velqora_meta"),
            mock_scenarios=data.get("mock_scenarios"),
            started_at=data.get("started_at"),
            created_at=str(data["created_at"]),
            updated_at=str(data["updated_at"]),
        )


class VideoJobStore(Protocol):
    """Contract for Redis and in-memory Video Studio async job queues (zero secrets)."""

    async def submit_or_get_idempotent(
        self,
        *,
        user_id: str,
        idempotency_key: str,
        record: VideoJobRecord,
        enqueue: bool,
    ) -> tuple[VideoJobRecord, bool]: ...

    async def get_job(self, *, user_id: str, job_id: str) -> VideoJobRecord | None: ...

    async def get_job_for_worker(self, job_id: str) -> VideoJobRecord | None: ...

    async def save_job(self, record: VideoJobRecord) -> None: ...

    async def dequeue(self, *, timeout_seconds: int = 0) -> str | None: ...

    async def queue_length(self) -> int: ...

    async def list_running_jobs(self) -> list[VideoJobRecord]: ...

    async def inspect_raw_payloads(self) -> list[str]: ...


class RedisVideoJobStore:
    """Redis-backed idempotent async Video Studio queue (`velqora:queue:video_jobs`)."""

    def __init__(
        self,
        redis_client: Any,
        *,
        queue_key: str = VIDEO_JOBS_QUEUE_KEY,
        record_ttl_seconds: int = DEFAULT_VIDEO_JOB_RECORD_TTL_SECONDS,
    ) -> None:
        self._redis = redis_client
        self._queue_key = queue_key
        self._ttl = max(300, record_ttl_seconds)

    @staticmethod
    def _record_key(job_id: str) -> str:
        return f"{VIDEO_JOB_RECORD_PREFIX}{job_id}"

    @staticmethod
    def _idem_key(user_id: str, idempotency_key: str) -> str:
        return f"{VIDEO_IDEMPOTENCY_PREFIX}{user_id}:{_hash_idempotency_key(idempotency_key)}"

    async def submit_or_get_idempotent(
        self,
        *,
        user_id: str,
        idempotency_key: str,
        record: VideoJobRecord,
        enqueue: bool,
    ) -> tuple[VideoJobRecord, bool]:
        idem_k = self._idem_key(user_id, idempotency_key)
        claimed = await self._redis.set(idem_k, record.job_id, ex=self._ttl, nx=True)
        if not claimed:
            existing_id = await self._redis.get(idem_k)
            if existing_id:
                existing = await self.get_job(user_id=user_id, job_id=str(existing_id))
                if existing is not None:
                    return existing, False
        await self.save_job(record)
        if enqueue:
            await self._redis.rpush(self._queue_key, record.job_id)
        return record, True

    async def get_job_for_worker(self, job_id: str) -> VideoJobRecord | None:
        raw = await self._redis.get(self._record_key(job_id))
        if raw is None:
            return None
        text = raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)
        return VideoJobRecord.from_json(text)

    async def get_job(self, *, user_id: str, job_id: str) -> VideoJobRecord | None:
        rec = await self.get_job_for_worker(job_id)
        if rec is None or rec.user_id != user_id:
            return None
        return rec

    async def save_job(self, record: VideoJobRecord) -> None:
        await self._redis.set(self._record_key(record.job_id), record.to_json(), ex=self._ttl)
        if record.status == "running":
            await self._redis.sadd(VIDEO_RUNNING_SET_KEY, record.job_id)
        else:
            await self._redis.srem(VIDEO_RUNNING_SET_KEY, record.job_id)

    async def dequeue(self, *, timeout_seconds: int = 0) -> str | None:
        if timeout_seconds > 0:
            item = await self._redis.blpop(self._queue_key, timeout=timeout_seconds)
            if not item:
                return None
            val = item[1]
        else:
            val = await self._redis.lpop(self._queue_key)
            if val is None:
                return None
        return val.decode("utf-8") if isinstance(val, bytes) else str(val)

    async def queue_length(self) -> int:
        return int(await self._redis.llen(self._queue_key))

    async def list_running_jobs(self) -> list[VideoJobRecord]:
        members = await self._redis.smembers(VIDEO_RUNNING_SET_KEY)
        running: list[VideoJobRecord] = []
        for raw_id in members or ():
            jid = raw_id.decode("utf-8") if isinstance(raw_id, bytes) else str(raw_id)
            rec = await self.get_job_for_worker(jid)
            if rec is None or rec.status != "running":
                await self._redis.srem(VIDEO_RUNNING_SET_KEY, jid)
                continue
            running.append(rec)
        return running

    async def inspect_raw_payloads(self) -> list[str]:
        keys = await self._redis.keys(f"{VIDEO_JOB_RECORD_PREFIX}*")
        out: list[str] = []
        for k in keys or ():
            raw = await self._redis.get(k)
            if raw is not None:
                out.append(raw.decode("utf-8") if isinstance(raw, bytes) else str(raw))
        return out


class InMemoryVideoJobStore:
    """In-memory VideoJobStore double mirroring Redis semantics for local/unit tests."""

    def __init__(self) -> None:
        self._records: dict[str, str] = {}
        self._idem: dict[str, str] = {}
        self._queue: list[str] = []
        self._running: set[str] = set()

    @staticmethod
    def _idem_key(user_id: str, idempotency_key: str) -> str:
        return f"{user_id}:{_hash_idempotency_key(idempotency_key)}"

    async def submit_or_get_idempotent(
        self,
        *,
        user_id: str,
        idempotency_key: str,
        record: VideoJobRecord,
        enqueue: bool,
    ) -> tuple[VideoJobRecord, bool]:
        ik = self._idem_key(user_id, idempotency_key)
        existing_id = self._idem.get(ik)
        if existing_id is not None:
            existing = await self.get_job(user_id=user_id, job_id=existing_id)
            if existing is not None:
                return existing, False
        self._idem[ik] = record.job_id
        await self.save_job(record)
        if enqueue:
            self._queue.append(record.job_id)
        return record, True

    async def get_job_for_worker(self, job_id: str) -> VideoJobRecord | None:
        raw = self._records.get(job_id)
        return VideoJobRecord.from_json(raw) if raw is not None else None

    async def get_job(self, *, user_id: str, job_id: str) -> VideoJobRecord | None:
        rec = await self.get_job_for_worker(job_id)
        if rec is None or rec.user_id != user_id:
            return None
        return rec

    async def save_job(self, record: VideoJobRecord) -> None:
        self._records[record.job_id] = record.to_json()
        if record.status == "running":
            self._running.add(record.job_id)
        else:
            self._running.discard(record.job_id)

    async def dequeue(self, *, timeout_seconds: int = 0) -> str | None:
        del timeout_seconds
        if not self._queue:
            return None
        return self._queue.pop(0)

    async def queue_length(self) -> int:
        return len(self._queue)

    async def list_running_jobs(self) -> list[VideoJobRecord]:
        out: list[VideoJobRecord] = []
        for jid in list(self._running):
            rec = await self.get_job_for_worker(jid)
            if rec is None or rec.status != "running":
                self._running.discard(jid)
            else:
                out.append(rec)
        return out

    async def inspect_raw_payloads(self) -> list[str]:
        return list(self._records.values())


async def build_video_job_response_dict(
    *,
    record: VideoJobRecord,
    media_repo: MediaRepository,
    r2_storage: R2StorageClient,
) -> dict[str, Any]:
    """Hydrate short-lived signed URLs (<= 900s) for video asset or storyboard frames."""
    download_url: str | None = None
    expires_in_seconds: int | None = None

    if record.asset_id and record.status == "succeeded":
        asset = await media_repo.get_asset(user_id=record.user_id, asset_id=record.asset_id)
        if asset is not None and asset.scan_status == "clean":
            url, ttl, _ = await r2_storage.generate_presigned_get_url(
                object_key=asset.object_key,
                expires_in=DEFAULT_SIGNED_URL_TTL_SECONDS,
                content_type=asset.mime_type,
            )
            download_url = url
            expires_in_seconds = ttl

    hydrated_frames: list[dict[str, Any]] = []
    for frame in record.frame_records:
        fid = str(frame["asset_id"])
        f_asset = await media_repo.get_asset(user_id=record.user_id, asset_id=fid)
        if f_asset is None or f_asset.scan_status != "clean":
            continue
        f_url, f_ttl, _ = await r2_storage.generate_presigned_get_url(
            object_key=f_asset.object_key,
            expires_in=DEFAULT_SIGNED_URL_TTL_SECONDS,
            content_type=f_asset.mime_type,
        )
        hydrated_frames.append(
            {
                "frame_index": int(frame["frame_index"]),
                "scene_description": redact_string(str(frame["scene_description"])),
                "asset_id": fid,
                "download_url": f_url,
                "expires_in_seconds": f_ttl,
                "provider_id": str(frame["provider_id"]),
                "model_id": str(frame["model_id"]),
            }
        )

    return {
        "job_id": record.job_id,
        "status": record.status,
        "mode": record.mode,
        "progress_pct": record.progress_pct,
        "prompt_summary": record.prompt_summary,
        "aspect_ratio": record.aspect_ratio,
        "retry_count": record.retry_count,
        "max_retries": record.max_retries,
        "max_duration_seconds": record.max_duration_seconds,
        "asset_id": record.asset_id,
        "download_url": download_url,
        "expires_in_seconds": expires_in_seconds,
        "frames": hydrated_frames,
        "provider_id": record.provider_id,
        "model_id": record.model_id,
        "error_code": record.error_code,
        "error_message": record.error_message,
        "velqora_meta": record.velqora_meta,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def _parse_four_scenes(raw_llm_output: str, base_prompt: str) -> list[str]:
    """Extract 4 sequential scene descriptions from LLM JSON or deterministic 4-act fallback."""
    cleaned = raw_llm_output.strip()
    if cleaned.startswith("```"):
        lines = [ln for ln in cleaned.splitlines() if not ln.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and isinstance(parsed.get("scenes"), list):
            scenes = [redact_string(str(s).strip()) for s in parsed["scenes"] if str(s).strip()]
            if len(scenes) >= 4:
                return scenes[:4]
    except ValueError:
        pass

    core = redact_string(base_prompt.strip())
    return [
        f"Establishing wide shot: {core}, dramatic opening atmosphere and lighting",
        f"Medium tracking shot: {core}, main subject motion and dynamic focal detail",
        f"Close-up dramatic beat: {core}, peak visual tension and rich surface textures",
        f"Closing panoramic resolution shot: {core}, balanced composition and horizon",
    ]


async def execute_storyboard_fallback(
    *,
    user_id: str,
    prompt: str,
    aspect_ratio: str,
    thread_id: str | None,
    privacy_shield: bool,
    acknowledge_free_quota_terms: bool,
    active_keys: Sequence[UserActiveKey],
    chat_executor: ChatGatewayExecutor,
    multimodal: MultimodalStudioExecutor,
    media_repo: MediaRepository,
    r2_storage: R2StorageClient,
    request_id: str,
    mock_scenarios: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], str, str, dict[str, Any]]:
    """Generate 4-scene breakdown via text LLM + 4 sequential keyframe images in private R2."""
    raw_breakdown = ""
    try:
        llm_res = await chat_executor.execute_completion(
            user_id=user_id,
            user_keys=active_keys,
            model="auto",
            messages=[
                ChatMessage(role="system", content=STORYBOARD_BREAKDOWN_SYSTEM_PROMPT),
                ChatMessage(role="user", content=f"Video concept: {prompt.strip()}"),
            ],
            agent_mode="general",
            privacy_shield=privacy_shield,
            temperature=0.4,
            max_tokens=500,
            request_id=request_id,
            mock_scenarios=mock_scenarios,
        )
        raw_breakdown = llm_res.completion.content
    except ChatExecutionExhaustedError:
        raw_breakdown = ""

    scenes = _parse_four_scenes(raw_breakdown, prompt)
    frame_records: list[dict[str, Any]] = []
    last_provider = "unknown"
    last_model = "unknown"
    last_meta: dict[str, Any] = {}

    for idx, scene_desc in enumerate(scenes, start=1):
        img_res = await multimodal.generate_image(
            user_id=user_id,
            prompt=f"Storyboard Frame {idx}/4 — {scene_desc}",
            aspect_ratio=aspect_ratio,
            style_preset="cinematic storyboard keyframe",
            requested_model="auto",
            active_keys=active_keys,
            request_id=f"{request_id}-sb{idx}",
            privacy_shield=privacy_shield,
            acknowledge_free_quota_terms=acknowledge_free_quota_terms,
            mock_scenarios=mock_scenarios,
        )
        aid = str(uuid.uuid4())
        fname = f"velqora-storyboard-f{idx}-{aid[:8]}.png"
        okey = await r2_storage.put_private_user_object(
            user_id=user_id,
            asset_id=aid,
            filename=fname,
            data=img_res.data,
            content_type=img_res.mime_type,
        )
        await media_repo.create_asset(
            asset_id=aid,
            user_id=user_id,
            thread_id=thread_id,
            studio_type="storyboard",
            direction="generated",
            object_key=okey,
            original_filename=fname,
            mime_type=img_res.mime_type,
            byte_size=len(img_res.data),
            sha256_hex=hashlib.sha256(img_res.data).hexdigest(),
            scan_status="clean",
            provider_id=img_res.meta.provider_id,
            model_id=img_res.meta.model_id,
            prompt_summary=redact_string(scene_desc[:300]),
            expires_at=datetime.now(UTC) + timedelta(days=GENERATED_STORYBOARD_TTL_DAYS),
        )
        last_provider = img_res.meta.provider_id
        last_model = img_res.meta.model_id
        last_meta = img_res.meta.to_dict()
        frame_records.append(
            {
                "frame_index": idx,
                "scene_description": redact_string(scene_desc),
                "asset_id": aid,
                "provider_id": last_provider,
                "model_id": last_model,
            }
        )

    return frame_records, last_provider, last_model, last_meta


class VideoStudioWorker:
    """Async Redis Video Studio worker with bounded exponential retries & hard timeouts."""

    def __init__(
        self,
        *,
        job_store: VideoJobStore,
        auth_repo: AuthRepository,
        media_repo: MediaRepository,
        r2_storage: R2StorageClient,
        multimodal: MultimodalStudioExecutor,
        base_backoff_seconds: float = 0.05,
        clock: Callable[[], datetime] | None = None,
        on_transition: Callable[[VideoJobRecord], Awaitable[None] | None] | None = None,
    ) -> None:
        self._store = job_store
        self._auth_repo = auth_repo
        self._media_repo = media_repo
        self._r2 = r2_storage
        self._multimodal = multimodal
        self._base_backoff = max(0.0, base_backoff_seconds)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._on_transition = on_transition

    async def _emit_transition(self, record: VideoJobRecord) -> None:
        if self._on_transition is None:
            return
        maybe_coro = self._on_transition(record)
        if asyncio.iscoroutine(maybe_coro):
            await maybe_coro

    def _is_past_deadline(self, record: VideoJobRecord, now: datetime) -> bool:
        started = _parse_iso(record.started_at)
        if started is None:
            return False
        return (now - started).total_seconds() > record.max_duration_seconds

    async def _mark_timed_out(self, record: VideoJobRecord, now: datetime) -> VideoJobRecord:
        record.status = "timed_out"
        record.error_code = "JOB_TIMED_OUT"
        record.error_message = (
            f"Video generation exceeded hard timeout of {record.max_duration_seconds} seconds."
        )
        record.updated_at = now.isoformat()
        await self._store.save_job(record)
        await self._emit_transition(record)
        return record

    async def process_next(self, *, dequeue_timeout_seconds: int = 0) -> VideoJobRecord | None:
        """Pop and process one queued video job (`queued` -> `running` -> `succeeded`/`failed`)."""
        job_id = await self._store.dequeue(timeout_seconds=dequeue_timeout_seconds)
        if job_id is None:
            return None
        record = await self._store.get_job_for_worker(job_id)
        if record is None or record.status in {"succeeded", "failed", "timed_out"}:
            return record

        now = self._clock()
        record.status = "running"
        record.progress_pct = 20
        if record.started_at is None:
            record.started_at = now.isoformat()
        record.updated_at = now.isoformat()
        await self._store.save_job(record)
        await self._emit_transition(record)

        if self._is_past_deadline(record, self._clock()):
            return await self._mark_timed_out(record, self._clock())

        key_rows = await self._auth_repo.list_key_metadata(record.user_id)
        user_keys = [
            UserActiveKey(key_id=r.key_id, provider_id=r.provider_id, status=r.status)
            for r in key_rows
        ]

        while True:
            if self._is_past_deadline(record, self._clock()):
                return await self._mark_timed_out(record, self._clock())

            try:
                vid_res = await self._multimodal.generate_video(
                    user_id=record.user_id,
                    prompt=record.prompt,
                    aspect_ratio=record.aspect_ratio,
                    duration_seconds=record.duration_seconds,
                    requested_model=record.requested_model,
                    active_keys=user_keys,
                    request_id=f"vidjob-{record.job_id[:12]}-r{record.retry_count}",
                    privacy_shield=record.privacy_shield,
                    allow_paid_escalation=record.allow_paid_escalation,
                    acknowledge_free_quota_terms=record.acknowledge_free_quota_terms,
                    mock_scenarios=record.mock_scenarios,
                )

                if self._is_past_deadline(record, self._clock()):
                    return await self._mark_timed_out(record, self._clock())

                asset_id = str(uuid.uuid4())
                filename = f"velqora-video-{asset_id[:8]}.mp4"
                object_key = await self._r2.put_private_user_object(
                    user_id=record.user_id,
                    asset_id=asset_id,
                    filename=filename,
                    data=vid_res.data,
                    content_type="video/mp4",
                )
                await self._media_repo.create_asset(
                    asset_id=asset_id,
                    user_id=record.user_id,
                    thread_id=record.thread_id,
                    studio_type="video",
                    direction="generated",
                    object_key=object_key,
                    original_filename=filename,
                    mime_type="video/mp4",
                    byte_size=len(vid_res.data),
                    sha256_hex=hashlib.sha256(vid_res.data).hexdigest(),
                    scan_status="clean",
                    provider_id=vid_res.meta.provider_id,
                    model_id=vid_res.meta.model_id,
                    prompt_summary=record.prompt_summary,
                    expires_at=self._clock() + timedelta(days=GENERATED_VIDEO_TTL_DAYS),
                )

                done_now = self._clock()
                record.status = "succeeded"
                record.progress_pct = 100
                record.asset_id = asset_id
                record.provider_id = vid_res.meta.provider_id
                record.model_id = vid_res.meta.model_id
                record.velqora_meta = vid_res.meta.to_dict()
                record.error_code = None
                record.error_message = None
                record.updated_at = done_now.isoformat()
                await self._store.save_job(record)
                await self._emit_transition(record)
                return record

            except AlibabaTermsRequiredError as exc:
                err_now = self._clock()
                record.status = "failed"
                record.error_code = exc.code
                record.error_message = exc.message
                record.updated_at = err_now.isoformat()
                await self._store.save_job(record)
                await self._emit_transition(record)
                return record

            except ChatExecutionExhaustedError as exc:
                is_transient = exc.status_code in {429, 502, 503, 504}
                if is_transient and record.retry_count < record.max_retries:
                    record.retry_count += 1
                    record.progress_pct = min(80, 20 + (record.retry_count * 20))
                    record.updated_at = self._clock().isoformat()
                    await self._store.save_job(record)
                    await self._emit_transition(record)

                    backoff = self._base_backoff * (2 ** (record.retry_count - 1))
                    if backoff > 0:
                        await asyncio.sleep(min(backoff, 5.0))
                    continue

                err_now = self._clock()
                record.status = "failed"
                record.error_code = exc.code
                record.error_message = redact_string(exc.message)
                record.updated_at = err_now.isoformat()
                await self._store.save_job(record)
                await self._emit_transition(record)
                return record


async def sweep_orphaned_video_jobs(
    job_store: VideoJobStore,
    *,
    now: datetime | None = None,
) -> int:
    """Transition stuck `running` video jobs past `max_duration_seconds` to `timed_out`."""
    ref_now = now or datetime.now(UTC)
    running = await job_store.list_running_jobs()
    swept = 0
    for rec in running:
        started = _parse_iso(rec.started_at) or _parse_iso(rec.created_at)
        if started is None:
            continue
        elapsed = (ref_now - started).total_seconds()
        if elapsed > rec.max_duration_seconds:
            rec.status = "timed_out"
            rec.error_code = "ORPHANED_JOB_TIMEOUT"
            rec.error_message = (
                f"Video job exceeded hard timeout ({rec.max_duration_seconds}s) and was "
                "marked timed_out by the orphan sweeper."
            )
            rec.updated_at = ref_now.isoformat()
            await job_store.save_job(rec)
            swept += 1
    return swept


async def cleanup_expired_media_assets(
    *,
    media_repo: MediaRepository,
    r2_storage: R2StorageClient,
    user_ids: Sequence[str] | None = None,
    as_of: datetime | None = None,
) -> int:
    """Purge R2 media objects past `expires_at` and mark `app.media_assets` rows deleted."""
    cutoff = as_of or datetime.now(UTC)
    if user_ids is not None:
        candidates = []
        for uid in user_ids:
            candidates.extend(await media_repo.list_expired_assets(user_id=uid, as_of=cutoff))
    else:
        candidates = await media_repo.list_all_expired_assets(as_of=cutoff)

    purged = 0
    for asset in candidates:
        await r2_storage.delete_object(object_key=asset.object_key)
        await media_repo.update_asset_scan(
            user_id=asset.user_id,
            asset_id=asset.asset_id,
            scan_status="deleted",
        )
        purged += 1
    return purged
