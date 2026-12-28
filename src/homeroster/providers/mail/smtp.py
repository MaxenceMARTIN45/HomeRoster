"""SMTP mailer (works with Gmail app passwords, Fastmail, Proton Bridge, a self-hosted relay...).

Options (``mail:`` section): host, port (465 = implicit TLS, 587 = STARTTLS), username, password,
from_name (default: "<owner>'s server"), from_address (default: username), admin_email (alerts; default: from_address).
"""

from __future__ import annotations

import asyncio
import smtplib
import ssl
import uuid
from collections.abc import Callable
from email.message import EmailMessage
from email.utils import formataddr, localtime, make_msgid
from typing import Any

from ..base import Health, ServiceError
from ..registry import register_mail
from .base import Attachment, InlineImage, Mailer

# The tests replace this with a function that captures messages instead of sending them.
SENDER: Callable[[EmailMessage], None] | None = None


def _reason(error: Exception) -> str:
    """What the server answered (code and text, e.g. a quota or a spam filter), or the kind of failure when it said nothing."""
    if isinstance(error, smtplib.SMTPRecipientsRefused) and error.recipients:
        code, answer = next(iter(error.recipients.values()))
    elif isinstance(error, smtplib.SMTPResponseException):
        code, answer = error.smtp_code, error.smtp_error
    else:
        return error.__class__.__name__
    text = answer.decode("utf-8", "replace") if isinstance(answer, bytes) else str(answer)
    return f"{code} {' '.join(text.split())}"[:400]


@register_mail("smtp")
class SmtpMailer(Mailer):
    label = "E-mail (SMTP)"

    def __init__(self, options: dict[str, Any]):
        super().__init__(options)
        self.host = str(options.get("host") or "")
        self.port = int(options.get("port") or 465)
        self.username = str(options.get("username") or "")
        self.password = str(options.get("password") or "").replace(" ", "")
        self.from_address = str(options.get("from_address") or self.username)
        self.from_name = str(options.get("from_name") or "")

    @property
    def admin_address(self) -> str:
        return str(self.options.get("admin_email") or self.from_address)

    def configured(self) -> bool:
        return bool(self.host and self.from_address and (self.password or not self.username))

    def _connect(self) -> smtplib.SMTP:
        context = ssl.create_default_context()
        if self.port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(self.host, self.port, context=context, timeout=20)
        else:
            server = smtplib.SMTP(self.host, self.port, timeout=20)
            server.starttls(context=context)
        if self.username:
            server.login(self.username, self.password)
        return server

    def _send_sync(self, message: EmailMessage) -> None:
        if SENDER is not None:
            SENDER(message)
            return
        with self._connect() as server:
            server.send_message(message)

    def build(self, to: str, subject: str, html: str, text: str,
              images: list[InlineImage] | tuple[InlineImage, ...] = (),
              attachments: list[Attachment] | tuple[Attachment, ...] = (), sender: str = "") -> EmailMessage:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = formataddr((self.from_name or sender or "HomeRoster", self.from_address))
        message["To"] = to
        message["Date"] = localtime()  # required (RFC 5322): some servers refuse an e-mail without it
        domain = self.from_address.rsplit("@", 1)[-1] or None
        message["Message-ID"] = make_msgid(domain=domain)
        # Gmail groups e-mails with the same subject into a conversation, then folds what they have in common behind
        # "..." buttons in the middle of the page. A reference of its own keeps each e-mail apart, and whole.
        message["References"] = make_msgid(domain=domain)
        message["X-Entity-Ref-ID"] = uuid.uuid4().hex
        message.set_content(text)
        message.add_alternative(html, subtype="html")
        html_part = message.get_payload()[-1]
        # Images with a public URL are linked, not attached: Gmail lists attached images as attachments.
        # The others travel inline, without a file name (a name makes some clients show them as files).
        for image in images:
            if not image.url:
                html_part.add_related(image.data, maintype="image", subtype=image.subtype, cid=f"<{image.cid}>",
                                      disposition="inline")
        for file in attachments:
            message.add_attachment(file.data, maintype="application", subtype="octet-stream", filename=file.filename)
        return message

    async def send(self, to: str, subject: str, html: str, text: str,
                   images: list[InlineImage] | tuple[InlineImage, ...] = (),
                   attachments: list[Attachment] | tuple[Attachment, ...] = (), sender: str = "") -> None:
        if not self.configured():
            raise ServiceError(self.label, "errors.not_configured")
        message = self.build(to, subject, html, text, images, attachments, sender)
        try:
            await asyncio.to_thread(self._send_sync, message)
        except smtplib.SMTPAuthenticationError as e:
            raise ServiceError(self.label, "errors.smtp_auth") from e
        except (smtplib.SMTPException, OSError) as e:
            raise ServiceError(self.label, "errors.smtp_send", kind=_reason(e)) from e

    async def health(self) -> Health:
        if not self.configured():
            return Health.from_error(ServiceError(self.label, "errors.not_configured"))
        if SENDER is not None:
            return Health(ok=True, message="", version=self.host)
        try:
            await asyncio.to_thread(lambda: self._connect().quit())
            return Health(ok=True, message="", version=self.host)
        except smtplib.SMTPAuthenticationError:
            return Health.from_error(ServiceError(self.label, "errors.smtp_auth"))
        except (smtplib.SMTPException, OSError) as e:
            return Health.from_error(ServiceError(self.label, "errors.smtp_send", kind=_reason(e)))
