"""EmailProvider interface, Console/Mailpit implementations, and security alert helpers."""

from __future__ import annotations

import asyncio
import logging
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage as StdEmailMessage
from typing import Protocol

from .logging import redact_secrets

logger = logging.getLogger("velqora.api.email")


@dataclass(frozen=True)
class EmailMessage:
    """Outbound transactional or security-alert email (never contains key material)."""

    to: str
    subject: str
    body: str


class EmailProvider(Protocol):
    """Email delivery interface."""

    async def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailProvider:
    """Development email provider logging scrubbed notices without key material."""

    async def send(self, message: EmailMessage) -> None:
        logger.info(
            "EMAIL_DISPATCHED to=%s subject=%s",
            message.to,
            redact_secrets(message.subject),
        )


class MailpitEmailProvider:
    """Local SMTP email provider targeting Mailpit (infra/docker-compose.local.yml)."""

    def __init__(self, *, host: str, port: int, sender: str) -> None:
        self._host = host
        self._port = port
        self._sender = sender

    def _send_sync(self, message: EmailMessage) -> None:
        msg = StdEmailMessage()
        msg["From"] = self._sender
        msg["To"] = message.to
        msg["Subject"] = redact_secrets(message.subject)
        msg.set_content(redact_secrets(message.body))
        with smtplib.SMTP(self._host, self._port, timeout=5) as smtp:
            smtp.send_message(msg)

    async def send(self, message: EmailMessage) -> None:
        try:
            await asyncio.to_thread(self._send_sync, message)
        except Exception:
            logger.warning("Failed to send email via Mailpit to=%s", message.to)


async def send_security_alert(
    provider: EmailProvider,
    *,
    to_email: str,
    event_title: str,
    detail: str,
) -> None:
    """Dispatch a zero-secret security notification email."""
    safe_subject = f"[VELQORA Security] {redact_secrets(event_title)}"
    safe_body = (
        f"{redact_secrets(detail)}\n\n"
        "If you did not perform this action, revoke your active sessions immediately."
    )
    await provider.send(EmailMessage(to=to_email, subject=safe_subject, body=safe_body))
