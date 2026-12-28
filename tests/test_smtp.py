"""The SMTP mailer: headers every e-mail needs, and the server's own words when it refuses one."""

from __future__ import annotations

import asyncio
import smtplib
from datetime import UTC, datetime

import pytest

from homeroster.providers.base import ServiceError
from homeroster.providers.mail import smtp


def _send(roster) -> None:
    asyncio.run(roster.mail.send("julia@example.com", "Hi", "<p>Hi</p>", "Hi"))


def test_every_email_has_a_date(roster, homelab):
    _send(roster)
    [mail] = homelab.mails
    assert abs((datetime.now(UTC) - mail["Date"].datetime).total_seconds()) < 60


@pytest.mark.parametrize(("error", "reason"), [
    (smtplib.SMTPDataError(550, b"5.4.5 Daily user sending\n limit exceeded."), "550 5.4.5 Daily user sending limit exceeded."),
    (smtplib.SMTPSenderRefused(553, b"not yours", "a@example.com"), "553 not yours"),
    (smtplib.SMTPRecipientsRefused({"julia@example.com": (550, b"unknown user")}), "550 unknown user"),
    (smtplib.SMTPServerDisconnected("closed"), "SMTPServerDisconnected"),
    (TimeoutError(), "TimeoutError"),
])
def test_a_refusal_says_why(roster, monkeypatch, error, reason):
    def sender(message):
        raise error
    monkeypatch.setattr(smtp, "SENDER", sender)
    with pytest.raises(ServiceError) as caught:
        _send(roster)
    assert caught.value.message.endswith(f"could not send: {reason}")
