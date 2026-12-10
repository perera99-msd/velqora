"""Private Cloudflare R2 (S3-compatible) storage client with short-lived signed URLs."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import quote

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from ..db.media_repository import MediaRepository
from .validator import sanitize_filename

MIN_SIGNED_URL_TTL_SECONDS = 30
DEFAULT_SIGNED_URL_TTL_SECONDS = 300
MAX_SIGNED_URL_TTL_SECONDS = 900


def clamp_signed_url_ttl(expires_in: int | None) -> int:
    """Enforce short-lived signed URL TTL invariant (30s <= ttl <= 900s)."""
    val = DEFAULT_SIGNED_URL_TTL_SECONDS if expires_in is None else int(expires_in)
    return max(MIN_SIGNED_URL_TTL_SECONDS, min(val, MAX_SIGNED_URL_TTL_SECONDS))


def quarantine_object_key(user_id: str, asset_id: str, filename: str) -> str:
    """Build private R2 quarantine prefix key: quarantine/{user_id}/{asset_id}/{filename}."""
    return f"quarantine/{user_id}/{asset_id}/{sanitize_filename(filename)}"


def private_user_object_key(user_id: str, asset_id: str, filename: str) -> str:
    """Build private R2 clean user prefix key: users/{user_id}/{asset_id}/{filename}."""
    return f"users/{user_id}/{asset_id}/{sanitize_filename(filename)}"


class R2StorageClient(Protocol):
    """Contract for private Cloudflare R2 storage (real boto3 S3v4 + local/test double)."""

    async def put_quarantine_object(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        data: bytes,
        content_type: str,
    ) -> str: ...

    async def put_private_user_object(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        data: bytes,
        content_type: str,
    ) -> str: ...

    async def get_object_bytes(self, *, object_key: str) -> bytes | None: ...

    async def promote_to_private_user_storage(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        quarantine_key: str,
        content_type: str,
    ) -> str: ...

    async def delete_object(self, *, object_key: str) -> bool: ...

    async def purge_user_objects(self, *, user_id: str) -> int: ...

    async def generate_presigned_get_url(
        self,
        *,
        object_key: str,
        expires_in: int = DEFAULT_SIGNED_URL_TTL_SECONDS,
        content_type: str | None = None,
    ) -> tuple[str, int, datetime]: ...


class Boto3R2StorageClient:
    """Private Cloudflare R2 S3-compatible client (SigV4, zero public bucket access)."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket_name: str,
        access_key_id: str,
        secret_access_key: str,
        region_name: str = "auto",
    ) -> None:
        self._bucket = bucket_name
        self._client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region_name,
            config=BotoConfig(signature_version="s3v4"),
        )

    async def put_quarantine_object(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        data: bytes,
        content_type: str,
    ) -> str:
        key = quarantine_object_key(user_id, asset_id, filename)
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    async def put_private_user_object(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        data: bytes,
        content_type: str,
    ) -> str:
        key = private_user_object_key(user_id, asset_id, filename)
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )
        return key

    async def get_object_bytes(self, *, object_key: str) -> bytes | None:
        def _fetch() -> bytes | None:
            try:
                resp = self._client.get_object(Bucket=self._bucket, Key=object_key)
                body = resp["Body"]
                raw: bytes = body.read()
                body.close()
                return raw
            except ClientError:
                return None

        return await asyncio.to_thread(_fetch)

    async def promote_to_private_user_storage(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        quarantine_key: str,
        content_type: str,
    ) -> str:
        dest_key = private_user_object_key(user_id, asset_id, filename)
        await asyncio.to_thread(
            self._client.copy_object,
            Bucket=self._bucket,
            CopySource={"Bucket": self._bucket, "Key": quarantine_key},
            Key=dest_key,
            ContentType=content_type,
            MetadataDirective="REPLACE",
        )
        await self.delete_object(object_key=quarantine_key)
        return dest_key

    async def delete_object(self, *, object_key: str) -> bool:
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self._bucket,
            Key=object_key,
        )
        return True

    async def purge_user_objects(self, *, user_id: str) -> int:
        deleted = 0
        for prefix in (f"users/{user_id}/", f"quarantine/{user_id}/"):
            continuation: str | None = None
            while True:
                kwargs: dict[str, Any] = {"Bucket": self._bucket, "Prefix": prefix}
                if continuation:
                    kwargs["ContinuationToken"] = continuation
                resp = await asyncio.to_thread(self._client.list_objects_v2, **kwargs)
                for obj in resp.get("Contents", []):
                    key = str(obj.get("Key", ""))
                    if key:
                        await self.delete_object(object_key=key)
                        deleted += 1
                if not resp.get("IsTruncated"):
                    break
                continuation = resp.get("NextContinuationToken")
        return deleted

    async def generate_presigned_get_url(
        self,
        *,
        object_key: str,
        expires_in: int = DEFAULT_SIGNED_URL_TTL_SECONDS,
        content_type: str | None = None,
    ) -> tuple[str, int, datetime]:
        ttl = clamp_signed_url_ttl(expires_in)
        params: dict[str, Any] = {"Bucket": self._bucket, "Key": object_key}
        if content_type:
            params["ResponseContentType"] = content_type
        url: str = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params=params,
            ExpiresIn=ttl,
        )
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
        return url, ttl, expires_at


class InMemoryR2StorageClient:
    """Zero-network private R2 storage double for local development and CI tests."""

    def __init__(
        self,
        *,
        bucket_name: str = "velqora-private-local",
        base_url: str = "https://r2-local.velqora.invalid",
    ) -> None:
        self._bucket = bucket_name
        self._base_url = base_url.rstrip("/")
        self._signing_secret = secrets.token_bytes(32)
        self._objects: dict[str, tuple[bytes, str]] = {}

    def object_exists(self, object_key: str) -> bool:
        return object_key in self._objects

    async def put_quarantine_object(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        data: bytes,
        content_type: str,
    ) -> str:
        key = quarantine_object_key(user_id, asset_id, filename)
        self._objects[key] = (bytes(data), content_type)
        return key

    async def put_private_user_object(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        data: bytes,
        content_type: str,
    ) -> str:
        key = private_user_object_key(user_id, asset_id, filename)
        self._objects[key] = (bytes(data), content_type)
        return key

    async def get_object_bytes(self, *, object_key: str) -> bytes | None:
        entry = self._objects.get(object_key)
        return entry[0] if entry is not None else None

    async def promote_to_private_user_storage(
        self,
        *,
        user_id: str,
        asset_id: str,
        filename: str,
        quarantine_key: str,
        content_type: str,
    ) -> str:
        entry = self._objects.get(quarantine_key)
        if entry is None:
            raise FileNotFoundError(f"Quarantine object not found: {quarantine_key}")
        dest_key = private_user_object_key(user_id, asset_id, filename)
        self._objects[dest_key] = (entry[0], content_type)
        del self._objects[quarantine_key]
        return dest_key

    async def delete_object(self, *, object_key: str) -> bool:
        return self._objects.pop(object_key, None) is not None

    async def purge_user_objects(self, *, user_id: str) -> int:
        prefixes = (f"users/{user_id}/", f"quarantine/{user_id}/")
        keys_to_remove = [k for k in self._objects if k.startswith(prefixes)]
        for k in keys_to_remove:
            self._objects.pop(k, None)
        return len(keys_to_remove)

    async def generate_presigned_get_url(
        self,
        *,
        object_key: str,
        expires_in: int = DEFAULT_SIGNED_URL_TTL_SECONDS,
        content_type: str | None = None,
    ) -> tuple[str, int, datetime]:
        del content_type
        ttl = clamp_signed_url_ttl(expires_in)
        expires_at = datetime.now(UTC) + timedelta(seconds=ttl)
        exp_ts = int(expires_at.timestamp())
        sig = hmac.new(
            self._signing_secret,
            f"{self._bucket}:{object_key}:{exp_ts}".encode(),
            hashlib.sha256,
        ).hexdigest()[:32]
        encoded_key = quote(object_key, safe="/")
        url = (
            f"{self._base_url}/{self._bucket}/{encoded_key}"
            f"?X-Amz-Expires={ttl}&X-Amz-Signature={sig}"
        )
        return url, ttl, expires_at


async def purge_expired_assets(
    *,
    user_id: str,
    repo: MediaRepository,
    storage: R2StorageClient,
    as_of: datetime | None = None,
) -> int:
    """Delete expired R2 objects past expires_at and mark their DB rows deleted."""
    expired = await repo.list_expired_assets(user_id=user_id, as_of=as_of)
    purged = 0
    for asset in expired:
        await storage.delete_object(object_key=asset.object_key)
        await repo.update_asset_scan(
            user_id=user_id,
            asset_id=asset.asset_id,
            scan_status="deleted",
        )
        purged += 1
    return purged
