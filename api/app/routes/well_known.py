"""RFC 9116 `/.well-known/security.txt` responsible disclosure endpoint."""

from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

SECURITY_TXT_CONTENT = (
    "# RFC 9116 Security Disclosure Contact for VELQORA\n"
    "Contact: mailto:security@velqora.dev\n"
    "Expires: 2027-12-31T23:59:59Z\n"
    "Preferred-Languages: en\n"
    "Canonical: https://velqora.dev/.well-known/security.txt\n"
    "Policy: https://github.com/perera99-msd/velqora/blob/main/docs/SECURITY.md\n"
)

router = APIRouter(tags=["Security & Disclosure"])


@router.get("/.well-known/security.txt", response_class=PlainTextResponse)
async def get_security_txt() -> PlainTextResponse:
    """Serve RFC 9116 compliant security disclosure metadata."""
    return PlainTextResponse(
        content=SECURITY_TXT_CONTENT,
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )
