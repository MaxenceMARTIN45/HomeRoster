"""Announcements: a message the admin writes once and sends to the people they choose.

**One e-mail per recipient, always**: each has a single address in ``To`` and no Cc or Bcc, so nobody can see who else got
it. The text is the same for everybody, except ``{name}`` (the recipient's first name) and the few words around it
(header, footer), which are in the recipient's language.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass
from email.utils import parseaddr

from markupsafe import escape

from .. import db, logos, markup
from ..i18n import t
from ..providers.base import ServiceError, error_message
from ..providers.mail.base import InlineImage
from ..templating import render
from .roster import Roster

log = logging.getLogger("homeroster")

PAUSE = 1.0  # seconds between two e-mails: mail providers take a burst for spam
LATE = 3600  # seconds: later than that (HomeRoster was off), a scheduled message may be out of date and is not sent
MAX_SCHEDULE = 366 * 86400
MAX_SUBJECT = 150
MAX_BODY = 20_000
MAX_NAME = 80  # of a template
MAX_IMAGE = 3_000_000  # bytes; the editor shrinks pictures well below this before sending them
CONTENT_WIDTH = 496  # pixels: the widest picture the e-mail's card can hold
EMAIL_RE = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+")


@dataclass(frozen=True)
class Kind:
    """A look for the e-mail. To add one: an entry in ``KINDS``, ``announce.kind_<id>`` and, for a text to start from,
    ``announce.start_<id>`` in every locale."""

    emoji: str
    color: str  # for the clients without gradients
    gradient: str
    starter: bool = True


KINDS = {
    "news": Kind("✨", "#5a43ea", "linear-gradient(135deg,#4630d4 0%,#6647f5 42%,#5579fa 74%,#32b5f2 100%)"),
    "cinema": Kind("🎬", "#a3154f", "linear-gradient(135deg,#6d0f3c 0%,#a3154f 45%,#d92d58 78%,#f2643d 100%)", starter=False),
    "maintenance": Kind("🛠️", "#b4540a", "linear-gradient(135deg,#8f3d08 0%,#b4540a 50%,#d97a12 100%)"),
    "message": Kind("💬", "#0b7285", "linear-gradient(135deg,#0b5c73 0%,#0b7285 50%,#1098ad 100%)", starter=False),
}


@dataclass(frozen=True)
class Template:
    """A message to start from, for what is announced often. To add one: an entry in ``TEMPLATES``, then
    ``announce.template_<id>`` (its name), ``..._subject`` and ``..._body`` in every locale."""

    emoji: str
    kind: str
    media_button: bool = False  # ends with a button opening the media server
    body: str = ""  # another key than announce.template_<id>_body


TEMPLATES = {
    "films_week": Template("🎬", "cinema", media_button=True),
    "films_month": Template("🍿", "cinema", media_button=True),
    "series": Template("📺", "cinema", media_button=True),
    "features": Template("✨", "news", body="announce.start_news"),
    "maintenance": Template("🛠️", "maintenance", body="announce.start_maintenance"),
    "incident": Template("✅", "maintenance"),
}

#: Announcements being sent right now. Shared by every Roster: the Services page may replace it mid-run.
_sending: set[int] = set()


@dataclass(frozen=True)
class Recipient:
    name: str
    email: str
    language: str


def from_template(roster: Roster, template_id: str) -> dict[str, str]:
    """Kind, subject and body of a built-in template, in the admin's language."""
    template = TEMPLATES[template_id]
    body = t(template.body or f"announce.template_{template_id}_body")
    app = next((a for a in roster.apps.values() if a.data_kind == "media"), None) if template.media_button else None
    if app:
        body += f"\n\n[{t('announce.template_open', app=app.label)}]({app.public_url})"
    return {"kind": template.kind, "subject": t(f"announce.template_{template_id}_subject"), "body": body}


def is_sending(announcement_id: int) -> bool:
    return announcement_id in _sending


def recipients(person_ids: set[int], extra: str, language: str) -> tuple[list[Recipient], list[str]]:
    """The people chosen, then the addresses typed by hand (``a@b.c`` or ``Name <a@b.c>``, separated by commas, semicolons
    or lines), each address once. Also returns the typed entries that are not an address."""
    found = [Recipient(p["display_name"], p["email"].strip(), p["language"])
             for p in db.people() if p["id"] in person_ids and p["email"].strip()]
    invalid = []
    for entry in filter(None, (e.strip() for e in re.split(r"[,;\r\n]+", extra))):
        name, address = parseaddr(entry)
        if EMAIL_RE.fullmatch(address):
            found.append(Recipient(name or address.partition("@")[0], address, language))
        else:
            invalid.append(entry)
    unique: dict[str, Recipient] = {}
    for recipient in found:
        unique.setdefault(recipient.email.lower(), recipient)
    return list(unique.values()), invalid


async def compose(roster: Roster, kind: str, subject: str, body: str, name: str,
                  language: str) -> tuple[str, str, str, list[InlineImage]]:
    """Subject, HTML, text and inline images of the e-mail ``name`` receives."""
    logo = await roster.logo()
    blocks = markup.parse(body)
    text = markup.plain(blocks)
    attached: dict[str, InlineImage] = {}
    for block in markup.images(blocks):
        block["src"], block["width"] = block["url"], CONTENT_WIDTH
        if block["url"].startswith("image:"):
            image_id = block["url"].removeprefix("image:")
            data = db.image(image_id)
            size = logos.dimensions(data) if data else None
            block["src"] = f"cid:img-{image_id}" if data else ""  # an unknown one is left out by the template
            block["width"] = min(CONTENT_WIDTH, size[0]) if size else CONTENT_WIDTH
            if data:
                attached[image_id] = InlineImage(f"img-{image_id}", data, logos.image_type(data) or "png")
    ctx = {"kind": KINDS.get(kind, KINDS["message"]), "subject": subject, "owner": roster.config.owner, "blocks": blocks,
           "body_text": text, "preheader": " ".join(text.split())[:140], "rtl": t("_meta.direction", language) == "rtl",
           "homelab_logo_src": logo.src if logo else "", "homelab_logo_size": logos.fit(logo.data, 52) if logo else (52, 52)}
    name = " ".join(name.split())
    return (subject.replace("{name}", name),
            render("emails/announcement.html", lang=language, **ctx).replace("{name}", str(escape(name))),
            render("emails/announcement.txt", lang=language, **ctx).replace("{name}", name),
            [*([logo] if logo else []), *attached.values()])


async def send_one(roster: Roster, kind: str, subject: str, body: str, to: Recipient) -> None:
    if not roster.mail or not roster.mail.configured():
        raise ServiceError(t("status.kind_mail"), "errors.not_configured")
    title, html, text, images = await compose(roster, kind, subject, body, to.name, to.language)
    await roster.mail.send(to.email, title, html, text, images, sender=roster.sender(to.language))


async def deliver(roster: Roster, announcement_id: int) -> None:
    """Send it to every recipient who has not got it yet, one e-mail each. One failure does not stop the others."""
    message = db.announcement(announcement_id)
    if message is None or announcement_id in _sending:
        return
    _sending.add(announcement_id)
    try:
        left = [r for r in db.announcement_recipients(announcement_id) if r["status"] != "sent"]
        failed = 0
        for n, row in enumerate(left):
            if n:
                await asyncio.sleep(PAUSE)
            try:
                await send_one(roster, message["kind"], message["subject"], message["body"],
                               Recipient(row["name"], row["email"], row["language"]))
            except Exception as e:
                failed += 1
                log.warning("announcement %d: one e-mail not sent: %s", announcement_id, e)
                db.set_recipient_status(row["id"], "failed", error_message(e))
            else:
                db.set_recipient_status(row["id"], "sent")
        db.audit("announcement_sent", message["subject"],
                 t("announce.sent_count", sent=len(left) - failed, total=len(left)), not failed)
    finally:
        _sending.discard(announcement_id)


async def send_scheduled(roster: Roster) -> None:
    """Send the drafts whose time has come. The recipients are looked up now: someone deleted since then gets nothing.
    One that cannot be sent stays in the drafts, and the admin gets an e-mail."""
    now = time.time()
    while draft := db.due_draft(now):  # read again after each one: the next may have been changed during the sending
        people = json.loads(draft["people"])
        ids = {p["id"] for p in db.people()} if people is None else set(people)
        found, _ = recipients(ids, draft["extra"], draft["language"] or roster.config.language)
        reason = (t("announce.missed_late") if now - draft["scheduled_at"] > LATE else
                  t("announce.missed_nobody") if not found else "")
        if reason:
            db.miss_draft(draft["id"])
            db.audit("announcement_missed", draft["subject"], reason, False)
            await roster.alert_admin(t("alerts.schedule_missed"), f"{draft['subject']}: {reason}")
            continue
        aid = db.create_announcement(draft["token"], draft["kind"], draft["subject"], draft["body"],
                                     [(r.name, r.email, r.language) for r in found])  # also removes the draft
        if aid is None:  # already sent
            db.delete_draft(draft["id"])
            continue
        await deliver(roster, aid)
        sent = sum(r["status"] == "sent" for r in db.announcement_recipients(aid))
        if sent < len(found):
            await roster.alert_admin(t("alerts.schedule_failed"),
                                     f"{draft['subject']}: {t('announce.sent_count', sent=sent, total=len(found))}")
