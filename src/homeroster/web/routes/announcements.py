"""Announcements: write an e-mail, choose who gets it, send it (one e-mail per person), see what was sent."""

from __future__ import annotations

import asyncio
import base64
import secrets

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
          selected: set[int] | None = None, error: str = "", fresh: bool = False) -> HTMLResponse:
    """``selected`` None: everybody, the default. ``fresh``: a new message, where an unfinished one may be restored."""
    r = roster(request)
    people = [{"p": p, "apps": list(r.apps) if p["is_admin"] else sorted(db.grants_of(p["id"])),
               "checked": bool(p["email"]) and (selected is None or p["id"] in selected)} for p in db.people()]
    return page(request, "announcement_new.html", s, status=400 if error else 200, people=people, kinds=core.KINDS,
                kind=kind or next(iter(core.KINDS)), subject=subject, body=body, extra=extra, error=error,
                token=secrets.token_urlsafe(16), mail_ready=_mail_ready(r), max_subject=core.MAX_SUBJECT,
                max_body=core.MAX_BODY, fresh=fresh)


@router.get("/announcements", response_class=HTMLResponse)
async def announcements_page(request: Request):
    s = require_admin(request)
    return page(request, "announcements.html", s, rows=db.announcements(), kinds=core.KINDS, is_sending=core.is_sending,
                mail_ready=_mail_ready(roster(request)))


@router.get("/announcements/new", response_class=HTMLResponse)
async def announcement_new(request: Request, reuse: int = 0):
    s = require_admin(request)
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
    recipients, invalid = core.recipients(set(people), extra, current_language())
    error = (t("announce.no_smtp") if not _mail_ready(r) else
             t("announce.empty_message") if not subject or not body else
             t("announce.bad_address", items=", ".join(invalid)) if invalid else
             t("announce.no_recipient") if not recipients else "")
    if error:
        return _form(request, s, kind=kind, subject=subject, body=body, extra=extra, selected=set(people), error=error)
    aid = db.create_announcement(token, kind, subject, body, [(p.name, p.email, p.language) for p in recipients])
    if aid is None:
        return back("/announcements", t("announce.already_sent"), "warn")
    _send_in_background(r, aid)
    return back(f"/announcements/{aid}?sent=1")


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
