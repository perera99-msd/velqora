"""KmsProvider interface plus AWS KMS and LocalKmsProvider implementations."""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from app.core.config import BrokerSettings, KeyRef


class KmsError(RuntimeError):
    """Raised when KMS wrap or unwrap fails."""


class KmsProvider(Protocol):
    """Non-exportable KMS root-key wrapper interface (ADR-003-kms-vendor)."""

    async def wrap(self, dek: bytes, key_ref: KeyRef) -> bytes: ...

    async def unwrap(self, wrapped: bytes, key_ref: KeyRef) -> bytes: ...


class AwsKmsProvider:
    """Production AWS KMS implementation using IAM / OIDC workload identity."""

    def __init__(
        self,
        *,
        region_name: str,
        endpoint_url: str | None = None,
        aws_access_key_id: str | None = None,
        aws_secret_access_key: str | None = None,
    ) -> None:
        self._client: Any = boto3.client(
            "kms",
            region_name=region_name,
            endpoint_url=endpoint_url,
            aws_access_key_id=aws_access_key_id,
            aws_secret_access_key=aws_secret_access_key,
            config=BotoConfig(
                connect_timeout=3,
                read_timeout=5,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        )

    @staticmethod
    def _encryption_context(key_ref: KeyRef) -> dict[str, str]:
        return {
            "service": "velqora-key-broker",
            "key_version": str(key_ref.key_version),
        }

    def _wrap_sync(self, dek: bytes, key_ref: KeyRef) -> bytes:
        try:
            resp = self._client.encrypt(
                KeyId=key_ref.kms_key_id,
                Plaintext=dek,
                EncryptionContext=self._encryption_context(key_ref),
            )
            return bytes(resp["CiphertextBlob"])
        except Exception as exc:  # pragma: no cover - translated uniformly
            raise KmsError("KMS wrap operation failed") from exc

    def _unwrap_sync(self, wrapped: bytes, key_ref: KeyRef) -> bytes:
        try:
            resp = self._client.decrypt(
                CiphertextBlob=wrapped,
                KeyId=key_ref.kms_key_id,
                EncryptionContext=self._encryption_context(key_ref),
            )
            return bytes(resp["Plaintext"])
        except Exception as exc:  # pragma: no cover - translated uniformly
            raise KmsError("KMS unwrap operation failed") from exc

    async def wrap(self, dek: bytes, key_ref: KeyRef) -> bytes:
        return await asyncio.to_thread(self._wrap_sync, dek, key_ref)

    async def unwrap(self, wrapped: bytes, key_ref: KeyRef) -> bytes:
        return await asyncio.to_thread(self._unwrap_sync, wrapped, key_ref)


class LocalKmsProvider(AwsKmsProvider):
    """Local/CI KMS provider targeting nsmithuk/local-kms over AWS KMS HTTP protocol."""

    def __init__(self, *, endpoint_url: str, region_name: str = "us-east-1") -> None:
        super().__init__(
            region_name=region_name,
            endpoint_url=endpoint_url,
            aws_access_key_id="local",
            aws_secret_access_key="local",  # noqa: S106 - non-secret dummy value for local-kms
        )
        self._resolved_keys: dict[str, str] = {}

    def _resolve_key_id_sync(self, kms_key_id: str) -> str:
        if kms_key_id in self._resolved_keys:
            return self._resolved_keys[kms_key_id]
        if not kms_key_id.startswith("alias/"):
            return kms_key_id
        try:
            desc = self._client.describe_key(KeyId=kms_key_id)
            meta = desc["KeyMetadata"]
            resolved = str(meta.get("Arn") or meta["KeyId"])
            self._resolved_keys[kms_key_id] = resolved
            return resolved
        except ClientError:
            created = self._client.create_key(Description=f"VELQORA local-kms {kms_key_id}")
            meta = created["KeyMetadata"]
            key_id = str(meta["KeyId"])
            resolved = str(meta.get("Arn") or key_id)
            try:
                self._client.create_alias(AliasName=kms_key_id, TargetKeyId=key_id)
            except ClientError:
                pass
            self._resolved_keys[kms_key_id] = resolved
            return resolved

    def _wrap_sync(self, dek: bytes, key_ref: KeyRef) -> bytes:
        resolved_id = self._resolve_key_id_sync(key_ref.kms_key_id)
        return super()._wrap_sync(
            dek,
            KeyRef(kms_key_id=resolved_id, key_version=key_ref.key_version),
        )

    def _unwrap_sync(self, wrapped: bytes, key_ref: KeyRef) -> bytes:
        resolved_id = self._resolve_key_id_sync(key_ref.kms_key_id)
        return super()._unwrap_sync(
            wrapped,
            KeyRef(kms_key_id=resolved_id, key_version=key_ref.key_version),
        )


def build_kms_provider(cfg: BrokerSettings) -> KmsProvider:
    """Instantiate AwsKmsProvider or LocalKmsProvider from KMS_PROVIDER."""
    if cfg.kms_provider == "aws":
        return AwsKmsProvider(region_name=cfg.kms_region)
    if cfg.kms_provider == "local":
        return LocalKmsProvider(
            endpoint_url=cfg.local_kms_endpoint_url,
            region_name=cfg.kms_region,
        )
    raise ValueError(f"Unsupported KMS_PROVIDER: {cfg.kms_provider}")
