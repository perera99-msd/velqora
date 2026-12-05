"""Strict magic-byte, extension, MIME, and byte-cap validator for user uploads."""

from __future__ import annotations

import hashlib
import posixpath
import re
from dataclasses import dataclass
from typing import Literal

UploadCategory = Literal["image", "audio", "document"]

MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_AUDIO_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024  # 20 MB

_CATEGORY_LIMITS: dict[UploadCategory, int] = {
    "image": MAX_IMAGE_BYTES,
    "audio": MAX_AUDIO_BYTES,
    "document": MAX_DOCUMENT_BYTES,
}

_EXT_MAP: dict[str, tuple[UploadCategory, str]] = {
    ".png": ("image", "image/png"),
    ".jpg": ("image", "image/jpeg"),
    ".jpeg": ("image", "image/jpeg"),
    ".webp": ("image", "image/webp"),
    ".gif": ("image", "image/gif"),
    ".mp3": ("audio", "audio/mpeg"),
    ".wav": ("audio", "audio/wav"),
    ".ogg": ("audio", "audio/ogg"),
    ".m4a": ("audio", "audio/mp4"),
    ".webm": ("audio", "audio/webm"),
    ".pdf": ("document", "application/pdf"),
    ".docx": (
        "document",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    ".xlsx": (
        "document",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ),
    ".txt": ("document", "text/plain"),
    ".csv": ("document", "text/csv"),
}

_MIME_ALIASES: dict[str, set[str]] = {
    "image/jpeg": {"image/jpeg", "image/jpg"},
    "audio/mpeg": {"audio/mpeg", "audio/mp3"},
    "audio/wav": {"audio/wav", "audio/x-wav", "audio/wave"},
    "audio/mp4": {"audio/mp4", "audio/x-m4a", "audio/m4a"},
    "text/csv": {"text/csv", "application/csv", "text/plain"},
}

_EXECUTABLE_SIGNATURES: tuple[bytes, ...] = (
    b"MZ",  # DOS / Windows PE executable / DLL
    b"\x7fELF",  # Linux / Unix ELF binary
    b"\xfe\xed\xfa\xce",  # Mach-O 32-bit BE
    b"\xfe\xed\xfa\xcf",  # Mach-O 64-bit BE
    b"\xce\xfa\xed\xfe",  # Mach-O 32-bit LE
    b"\xcf\xfa\xed\xfe",  # Mach-O 64-bit LE
    b"\xca\xfe\xba\xbe",  # Mach-O Universal / Java class
    b"#!",  # Unix shell / script shebang
)

_ACTIVE_SCRIPT_MARKERS: tuple[bytes, ...] = (
    b"<svg",
    b"<script",
    b"<!doctype html",
    b"<html",
    b"<?php",
)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


class UploadValidationError(ValueError):
    """Raised when an uploaded file fails magic-byte, MIME, or size validation."""

    def __init__(self, *, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ValidatedUpload:
    """Verified upload metadata ready for R2 quarantine write."""

    filename: str
    canonical_mime: str
    category: UploadCategory
    byte_size: int
    sha256_hex: str


def sanitize_filename(raw_name: str) -> str:
    """Strip directory traversal, control chars, and unsafe symbols from filenames."""
    base = posixpath.basename(raw_name.replace("\\", "/")).strip()
    base = base.replace("\x00", "")
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        return "upload.bin"
    return cleaned[:200]


def _matches_magic_bytes(ext: str, data: bytes) -> bool:
    if ext == ".png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in {".jpg", ".jpeg"}:
        return data.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    if ext == ".gif":
        return data.startswith((b"GIF87a", b"GIF89a"))
    if ext == ".mp3":
        return data.startswith(b"ID3") or (
            len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0
        )
    if ext == ".wav":
        return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    if ext == ".ogg":
        return data.startswith(b"OggS")
    if ext == ".m4a":
        return len(data) >= 8 and data[4:8] == b"ftyp"
    if ext == ".webm":
        return data.startswith(b"\x1a\x45\xdf\xa3")
    if ext == ".pdf":
        return data.startswith(b"%PDF-")
    if ext in {".docx", ".xlsx"}:
        return data.startswith(b"PK\x03\x04")
    if ext in {".txt", ".csv"}:
        if b"\x00" in data[:4096]:
            return False
        try:
            data.decode("utf-8")
            return True
        except UnicodeDecodeError:
            return False
    return False


def validate_upload_bytes(
    *,
    filename: str,
    declared_mime: str | None,
    data: bytes,
) -> ValidatedUpload:
    """Validate upload extension, magic bytes, declared MIME, and category byte cap."""
    if not data:
        raise UploadValidationError(
            status_code=422,
            code="EMPTY_UPLOAD",
            message="Uploaded file is empty.",
        )

    safe_name = sanitize_filename(filename)
    dot_idx = safe_name.rfind(".")
    ext = safe_name[dot_idx:].lower() if dot_idx != -1 else ""
    if ext not in _EXT_MAP:
        raise UploadValidationError(
            status_code=422,
            code="UNSUPPORTED_FILE_TYPE",
            message=(
                f"File extension '{ext or 'none'}' is not allowed. "
                "Supported types: PNG, JPEG, WEBP, GIF, MP3, WAV, OGG, M4A, WEBM, "
                "PDF, DOCX, TXT, CSV, XLSX."
            ),
        )

    category, canonical_mime = _EXT_MAP[ext]
    max_bytes = _CATEGORY_LIMITS[category]
    if len(data) > max_bytes:
        raise UploadValidationError(
            status_code=413,
            code="FILE_TOO_LARGE",
            message=(
                f"File exceeds the maximum allowed size for {category} uploads "
                f"({max_bytes // (1024 * 1024)} MB)."
            ),
        )

    # Always block executable binaries before any further inspection
    for sig in _EXECUTABLE_SIGNATURES:
        if data.startswith(sig):
            raise UploadValidationError(
                status_code=422,
                code="DISALLOWED_EXECUTABLE",
                message="Executable or script binaries are prohibited.",
            )

    # Reject HTML/SVG script payloads disguised as image or binary files
    head_lower = data[:512].lstrip().lower()
    if category == "image" and any(marker in head_lower for marker in _ACTIVE_SCRIPT_MARKERS):
        raise UploadValidationError(
            status_code=422,
            code="DISALLOWED_ACTIVE_CONTENT",
            message="Active HTML/SVG script payloads are not permitted in image uploads.",
        )

    if not _matches_magic_bytes(ext, data):
        raise UploadValidationError(
            status_code=422,
            code="MAGIC_BYTE_MISMATCH",
            message=(
                f"File content signature does not match declared '{ext}' ({canonical_mime}) format."
            ),
        )

    norm_declared = (declared_mime or "").split(";")[0].strip().lower()
    if norm_declared and norm_declared != "application/octet-stream":
        allowed_mimes = _MIME_ALIASES.get(canonical_mime, {canonical_mime})
        if norm_declared not in allowed_mimes:
            raise UploadValidationError(
                status_code=422,
                code="MIME_MISMATCH",
                message=(
                    f"Declared Content-Type '{norm_declared}' does not match "
                    f"detected file type '{canonical_mime}'."
                ),
            )

    digest = hashlib.sha256(data).hexdigest()
    return ValidatedUpload(
        filename=safe_name,
        canonical_mime=canonical_mime,
        category=category,
        byte_size=len(data),
        sha256_hex=digest,
    )
