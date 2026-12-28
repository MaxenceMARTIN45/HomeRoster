"""Announcements: write an e-mail, choose who gets it, send it (one e-mail per person), see what was sent; drafts, templates."""

from __future__ import annotations

import asyncio
import base64
import json
import secrets
import time

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response

from ... import db
from ...core import announcements as core
from ...core.roster import Roster
from ...i18n import current_language, t
from ...logos import image_type
from ...providers.base import error_message
from ...templating import render
from ..deps import Redirect, back, check_csrf, flash_qs, page, require_admin, roster

router = APIRouter()
_tasks: set[asyncio.Task] = set()  # keeps the background sends from being garbage-collected

# E-mails rely on inline styles: allowed in the preview only (still no script). Framed by our own pages.
PREVIEW_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; img-src 'self' data: https:; style-src 'unsafe-inline'; "
                               "frame-ancestors 'self'; base-uri 'none'; form-action 'none'",
    "X-Frame-Options": "SAMEORIGIN"}


def _mail_ready(r: Roster) -> bool:
    return bool(r.mail and r.mail.configured())


def _clean(kind: str, subject: str, body: str) -> tuple[str, str, str]:
    """The fields as they are sent. A subject is a single line: a line break would break the e-mail's headers."""
    return (kind if kind in core.KINDS else next(iter(core.KINDS)), " ".join(subject.split())[:core.MAX_SUBJECT],
            body.replace("\r\n", "\n").strip()[:core.MAX_BODY])


def _announcement_or_404(aid: int):
    row = db.announcement(aid)
    if not row:
        raise Redirect("/announcements?" + flash_qs(t("announce.missing"), "error"))
    return row


def _draft_or_404(draft_id: int):
    row = db.draft(draft_id)
    if not row:
        raise Redirect("/announcements?" + flash_qs(t("announce.missing"), "error"))
    return row


def _template_or_404(template_id: int):
    row = db.template(template_id)
    if not row:
        raise Redirect("/announcements?" + flash_qs(t("announce.missing"), "error"))
    return row


def _error(r: Roster, subject: str, body: str, people: set[int], extra: str) -> str:
    """Why this message cannot be sent, or an empty text."""
    found, invalid = core.recipients(people, extra, current_language())
    return (t("announce.no_smtp") if not _mail_ready(r) else
            t("announce.empty_message") if not subject or not body else
            t("announce.bad_address", items=", ".join(invalid)) if invalid else
            t("announce.no_recipient") if not found else "")


def _to_store(people: set[int]) -> set[int] | None:
    """The people of a draft. None when everybody is chosen: those added meanwhile will be too."""
    return None if {p["id"] for p in db.people() if p["email"]} <= people else people


def _template_name(name: str, subject: str) -> str:
    return (" ".join(name.split()) or subject)[:core.MAX_NAME]


def _send_in_background(r: Roster, aid: int) -> None:
    task = asyncio.create_task(core.deliver(r, aid))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _preview_html(r: Roster, kind: str, subject: str, body: str) -> str:
    _, html, _, images = await core.compose(r, kind, subject, body, r.config.owner, current_language())
    for image in images:  # attached ones; linked ones load from their public URL, as in the e-mail
        src = (f"/announcements/images/{image.cid.removeprefix('img-')}" if image.cid.startswith("img-") else
               f"data:image/{image.subtype};base64,{base64.b64encode(image.data).decode()}")
        html = html.replace(f'src="cid:{image.cid}"', f'src="{src}"')
    return html


def _form(request: Request, s: dict, *, kind: str = "", subject: str = "", body: str = "", extra: str = "",
          selected: set[int] | None = None, error: str = "", fresh: bool = False, token: str = "",
          template: dict | None = None, send_at: float = 0) -> HTMLResponse:
    """``selected`` None: everybody, the default. ``fresh``: a new message, where an unfinished one may be restored.
    ``token``: of the draft or form shown again. ``template``: the page edits this template, there is nobody to send to.
    ``send_at``: the date shown in the "send later" field."""
    r = roster(request)
    people = [{"p": p, "apps": list(r.apps) if p["is_admin"] else sorted(db.grants_of(p["id"])),
               "checked": bool(p["email"]) and (selected is None or p["id"] in selected)} for p in db.people()]
    return page(request, "announcement_new.html", s, status=400 if error else 200, people=people, kinds=core.KINDS,
                kind=kind or next(iter(core.KINDS)), subject=subject, body=body, extra=extra, error=error,
                token=token or secrets.token_urlsafe(16), mail_ready=_mail_ready(r), max_subject=core.MAX_SUBJECT,
                max_body=core.MAX_BODY, max_name=core.MAX_NAME, fresh=fresh, edited=template, send_at=send_at,
                used_languages=sorted({p["p"]["language"] for p in people if p["p"]["email"]}),
                draft=db.draft_by_token(token) if token else None)


@router.get("/announcements", response_class=HTMLResponse)
async def announcements_page(request: Request):
    s = require_admin(request)
    drafts = db.drafts()
    return page(request, "announcements.html", s, rows=db.announcements(), kinds=core.KINDS, is_sending=core.is_sending,
                scheduled=sorted((d for d in drafts if d["scheduled_at"]), key=lambda d: d["scheduled_at"]),
                drafts=[d for d in drafts if not d["scheduled_at"]], builtin=core.TEMPLATES, templates=db.templates(),
                mail_ready=_mail_ready(roster(request)))


@router.get("/announcements/new", response_class=HTMLResponse)
async def announcement_new(request: Request, reuse: int = 0, template: str = ""):
    """``template``: the name of a built-in one, or the id of one of the admin's."""
    s = require_admin(request)
    if template in core.TEMPLATES:
        return _form(request, s, **core.from_template(roster(request), template))
    if template:
        row = _template_or_404(int(template) if template.isdecimal() and len(template) < 19 else 0)
        return _form(request, s, kind=row["kind"], subject=row["subject"], body=row["body"])
    if reuse:
        row = _announcement_or_404(reuse)
        return _form(request, s, kind=row["kind"], subject=row["subject"], body=row["body"])
    return _form(request, s, body=t("announce.start_news"), fresh=True)


@router.post("/announcements", response_class=HTMLResponse)
async def announcement_send(request: Request, csrf: str = Form(""), token: str = Form(...), kind: str = Form(""),
                            subject: str = Form(""), body: str = Form(""), extra: str = Form(""),
                            people: list[int] = Form([])):
    s = require_admin(request)
    check_csrf(s, csrf)
    r = roster(request)
    kind, subject, body = _clean(kind, subject, body)
    if error := _error(r, subject, body, set(people), extra):
        return _form(request, s, kind=kind, subject=subject, body=body, extra=extra, selected=set(people), error=error,
                     token=token)
    recipients, _ = core.recipients(set(people), extra, current_language())
    was_draft = db.draft_by_token(token) is not None
    aid = db.create_announcement(token, kind, subject, body, [(p.name, p.email, p.language) for p in recipients])
    if aid is None:
        return back("/announcements", t("announce.already_sent"), "warn")
    _send_in_background(r, aid)
    return back(f"/announcements/{aid}" + ("" if was_draft else "?sent=1"))  # sent=1 clears the browser's unsaved text


@router.post("/announcements/drafts", response_class=HTMLResponse)
async def draft_save(request: Request, csrf: str = Form(""), token: str = Form(...), kind: str = Form(""),
                     subject: str = Form(""), body: str = Form(""), extra: str = Form(""), people: list[int] = Form([])):
    """Keep the message as it is, unfinished or not: nothing is checked before it is sent."""
    s = require_admin(request)
    check_csrf(s, csrf)
    kind, subject, body = _clean(kind, subject, body)
    selected = set(people)
    if not subject and not body:
        return _form(request, s, kind=kind, extra=extra, selected=selected, error=t("announce.empty_draft"), token=token)
    old = db.draft_by_token(token)
    fields = (kind, subject, body, extra.strip(), _to_store(selected))
    draft_id = db.save_draft(token, *fields) or db.save_draft(secrets.token_urlsafe(16), *fields)  # sent meanwhile: a new one
    return back(f"/announcements/drafts/{draft_id}" + ("" if old else "?saved=1"),
                t("announce.unscheduled") if old and old["scheduled_at"] else t("announce.draft_saved"))


@router.post("/announcements/schedule", response_class=HTMLResponse)
async def draft_schedule(request: Request, csrf: str = Form(""), token: str = Form(...), kind: str = Form(""),
                         subject: str = Form(""), body: str = Form(""), extra: str = Form(""), people: list[int] = Form([]),
                         send_at: str = Form("")):
    """Send it later, by itself (``core.send_scheduled``). ``send_at``: a Unix time, worked out by app.js from the date typed
    in the browser's time zone, which may not be the server's."""
    s = require_admin(request)
    check_csrf(s, csrf)
    kind, subject, body = _clean(kind, subject, body)
    when = int(send_at) if send_at.isascii() and send_at.isdecimal() and len(send_at) < 12 else 0
    error = _error(roster(request), subject, body, set(people), extra)
    if not error and not 0 < when - time.time() <= core.MAX_SCHEDULE:
        error = t("announce.schedule_invalid")
    if error:
        return _form(request, s, kind=kind, subject=subject, body=body, extra=extra, selected=set(people), error=error,
                     token=token, send_at=when)
    new = db.draft_by_token(token) is None
    if db.save_draft(token, kind, subject, body, extra.strip(), _to_store(set(people)), when, current_language()) is None:
        return back("/announcements", t("announce.already_sent"), "warn")
    return back("/announcements" + ("?saved=1" if new else ""), t("announce.schedule_saved"))


@router.get("/announcements/drafts/{draft_id}", response_class=HTMLResponse)
async def draft_page(request: Request, draft_id: int):
    s = require_admin(request)
    row = _draft_or_404(draft_id)
    people = json.loads(row["people"])
    return _form(request, s, kind=row["kind"], subject=row["subject"], body=row["body"], extra=row["extra"],
                 selected=None if people is None else set(people), token=row["token"], send_at=row["scheduled_at"])


@router.post("/announcements/drafts/{draft_id}/delete")
async def draft_delete(request: Request, draft_id: int, csrf: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    db.delete_draft(draft_id)
    return back("/announcements", t("announce.draft_deleted"))


@router.post("/announcements/templates")
async def template_add(request: Request, csrf: str = Form(""), name: str = Form(""), kind: str = Form(""),
                       subject: str = Form(""), body: str = Form("")):
    """Called by app.js: the message being written stays on the screen."""
    s = require_admin(request)
    check_csrf(s, csrf)
    kind, subject, body = _clean(kind, subject, body)
    name = _template_name(name, subject)
    if not name or not body:
        return JSONResponse({"ok": False, "message": t("announce.empty_message")})
    db.add_template(name, kind, subject, body)
    return JSONResponse({"ok": True, "message": t("announce.template_saved", name=name)})


@router.get("/announcements/templates/{template_id}", response_class=HTMLResponse)
async def template_page(request: Request, template_id: int):
    s = require_admin(request)
    row = _template_or_404(template_id)
    return _form(request, s, kind=row["kind"], subject=row["subject"], body=row["body"], template=dict(row))


@router.post("/announcements/templates/{template_id}", response_class=HTMLResponse)
async def template_save(request: Request, template_id: int, csrf: str = Form(""), name: str = Form(""),
                        kind: str = Form(""), subject: str = Form(""), body: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    _template_or_404(template_id)
    kind, subject, body = _clean(kind, subject, body)
    title = _template_name(name, subject)
    if not title or not body:
        return _form(request, s, kind=kind, subject=subject, body=body, template={"id": template_id, "name": name},
                     error=t("announce.empty_message"))
    db.update_template(template_id, title, kind, subject, body)
    return back("/announcements", t("announce.template_saved", name=title))


@router.post("/announcements/templates/{template_id}/delete")
async def template_delete(request: Request, template_id: int, csrf: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    db.delete_template(template_id)
    return back("/announcements", t("announce.template_deleted"))


@router.get("/announcements/preview", response_class=HTMLResponse)
async def announcement_preview_frame(request: Request):
    """The empty page of the preview frame, which allows the inline styles of e-mails; app.js fills it."""
    require_admin(request)
    return HTMLResponse("<!doctype html><title></title>", headers=PREVIEW_HEADERS)


@router.post("/announcements/preview", response_class=HTMLResponse)
async def announcement_preview(request: Request, csrf: str = Form(""), kind: str = Form(""), subject: str = Form(""),
                               body: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    return HTMLResponse(await _preview_html(roster(request), *_clean(kind, subject, body)), headers=PREVIEW_HEADERS)


@router.post("/announcements/images")
async def announcement_image_add(request: Request, csrf: str = Form(""), file: UploadFile = File(...)):
    s = require_admin(request)
    check_csrf(s, csrf)
    data = await file.read(core.MAX_IMAGE + 1)
    if len(data) > core.MAX_IMAGE or not image_type(data):
        return JSONResponse({"error": t("announce.bad_image")}, status_code=400)
    return JSONResponse({"id": db.add_image(data)})


@router.get("/announcements/images/{image_id}")
async def announcement_image(request: Request, image_id: str):
    require_admin(request)
    data = db.image(image_id)
    if data is None:
        return Response(status_code=404)
    return Response(data, media_type=f"image/{image_type(data)}")


@router.post("/announcements/test")
async def announcement_test(request: Request, csrf: str = Form(""), kind: str = Form(""), subject: str = Form(""),
                            body: str = Form("")):
    """The e-mail as it will arrive, to the admin only."""
    s = require_admin(request)
    check_csrf(s, csrf)
    r = roster(request)
    kind, subject, body = _clean(kind, subject, body)
    if not _mail_ready(r):
        return JSONResponse({"ok": False, "message": t("announce.no_smtp")})
    if not subject or not body:
        return JSONResponse({"ok": False, "message": t("announce.empty_message")})
    address = r.mail.admin_address
    try:
        await core.send_one(r, kind, subject, body, core.Recipient(r.config.owner, address, current_language()))
    except Exception as e:
        return JSONResponse({"ok": False, "message": error_message(e)})
    return JSONResponse({"ok": True, "message": t("alerts.test_sent", email=address)})


def _progress(aid: int) -> dict:
    rows = db.announcement_recipients(aid)
    return {"recipients": rows, "sending": core.is_sending(aid), "sent": sum(r["status"] == "sent" for r in rows)}


@router.get("/announcements/{aid}", response_class=HTMLResponse)
async def announcement_page(request: Request, aid: int):
    s = require_admin(request)
    return page(request, "announcement.html", s, a=_announcement_or_404(aid), **_progress(aid))


@router.get("/announcements/{aid}/progress", response_class=HTMLResponse)
async def announcement_progress(request: Request, aid: int):
    s = require_admin(request)
    return HTMLResponse(render("_announcement_progress.html", a=_announcement_or_404(aid), csrf=s["csrf"], **_progress(aid)))


@router.get("/announcements/{aid}/preview", response_class=HTMLResponse)
async def announcement_sent_preview(request: Request, aid: int):
    require_admin(request)
    row = _announcement_or_404(aid)
    return HTMLResponse(await _preview_html(roster(request), row["kind"], row["subject"], row["body"]),
                        headers=PREVIEW_HEADERS)


@router.post("/announcements/{aid}/retry")
async def announcement_retry(request: Request, aid: int, csrf: str = Form("")):
    """Send it to those who did not get it: a failure, or HomeRoster restarted meanwhile."""
    s = require_admin(request)
    check_csrf(s, csrf)
    _announcement_or_404(aid)
    r = roster(request)
    if not _mail_ready(r):
        return back(f"/announcements/{aid}", t("announce.no_smtp"), "error")
    _send_in_background(r, aid)
    return back(f"/announcements/{aid}")


@router.post("/announcements/{aid}/delete")
async def announcement_delete(request: Request, aid: int, csrf: str = Form("")) -> Response:
    """Forget it, with the addresses it was sent to."""
    s = require_admin(request)
    check_csrf(s, csrf)
    _announcement_or_404(aid)
    if core.is_sending(aid):
        return back(f"/announcements/{aid}", t("announce.still_sending"), "error")
    db.delete_announcement(aid)
    return back("/announcements", t("announce.deleted"))
