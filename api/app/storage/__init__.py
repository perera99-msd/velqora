"""Private Cloudflare R2 storage & upload magic-byte validation (Trust Zone 3)."""

from .r2_client import (
    DEFAULT_SIGNED_URL_TTL_SECONDS,
    MAX_SIGNED_URL_TTL_SECONDS,
    MIN_SIGNED_URL_TTL_SECONDS,
    Boto3R2StorageClient,
    InMemoryR2StorageClient,
    R2StorageClient,
    private_user_object_key,
    purge_expired_assets,
    quarantine_object_key,
)
from .validator import (
    UploadValidationError,
    ValidatedUpload,
    sanitize_filename,
    validate_upload_bytes,
)

__all__ = [
    "Boto3R2StorageClient",
    "DEFAULT_SIGNED_URL_TTL_SECONDS",
    "InMemoryR2StorageClient",
    "MAX_SIGNED_URL_TTL_SECONDS",
    "MIN_SIGNED_URL_TTL_SECONDS",
    "R2StorageClient",
    "UploadValidationError",
    "ValidatedUpload",
    "private_user_object_key",
    "purge_expired_assets",
    "quarantine_object_key",
    "sanitize_filename",
    "validate_upload_bytes",
]
