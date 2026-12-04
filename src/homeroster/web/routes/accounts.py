"""Accounts: the accounts found in the apps that HomeRoster did not create, and how to take them over.

An account created directly in an app (before HomeRoster, or by hand since) escapes the central management:
removing the person in HomeRoster would not touch it, and their proxy access is not tied to it. This page
lists them per app and links each one to an existing person or to a new one, who is granted the app.
"""

from __future__ import annotations

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from ... import db
from ...i18n import current_language, t
from ...naming import SLUG_RE, slugify
from ...providers.base import ServiceError
from ...templating import render
from ..deps import EMAIL_RE, back, check_csrf, page, require_admin, roster

router = APIRouter()
PAGE = "/accounts"


@router.get(PAGE, response_class=HTMLResponse)
async def accounts_page(request: Request):
    """Opens at once; the lists come from the apps right after (``/accounts/list``)."""
    s = require_admin(request)
    return page(request, "accounts.html", s)


@router.get(PAGE + "/list", response_class=HTMLResponse)
async def accounts_list(request: Request):
    s = require_admin(request)
    found = await roster(request).unmanaged_accounts()
    return HTMLResponse(render("_accounts.html", found=found, people=db.people(), csrf=s["csrf"]))


@router.post(PAGE + "/adopt")
async def accounts_adopt(request: Request, csrf: str = Form(""), app_id: str = Form(...), external_id: str = Form(...),
                         person: str = Form(""), name: str = Form(""), email: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    r = roster(request)
    if app_id not in r.apps:
        return back(PAGE, t("errors.unknown_app"), "error")
    if person == "new":
        name = name.strip()
        slug = slugify(name)
        email = email.strip()
        if not name or len(name) > 40 or not SLUG_RE.fullmatch(slug or ""):
            return back(PAGE, t("people.name_invalid"), "error")
        if db.person_by_slug(slug):
            return back(PAGE, t("people.slug_taken", slug=slug), "error")
        if email and not EMAIL_RE.fullmatch(email):
            email = ""
        pid = db.create_person(slug, name, email, current_language())
    elif person.isdigit() and db.person_by_id(int(person)):
        pid = int(person)
    else:
        return back(PAGE, t("orphans.choose_person"), "error")
    try:
        login = await r.adopt_account(app_id, external_id, pid)
    except ServiceError as e:
        if person == "new":  # nothing to keep: the person was only created for this account
            db.run("DELETE FROM people WHERE id = ?", (pid,))
        return back(PAGE, e.message, "error")
    if person == "new":
        db.audit("person_created", slug, t("orphans.created_from", app=r.apps[app_id].label))
    report = await r.sync_access(reason="account adopted")
    target = db.person_by_id(pid)
    message = t("orphans.adopted", login=login, app=r.apps[app_id].label, name=target["display_name"])
    if not report["ok"]:
        return back(PAGE, message + " " + t("sync.failed", error=report.get("error", "")), "warn")
    return back(PAGE, message)
