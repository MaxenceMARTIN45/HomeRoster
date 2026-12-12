"""Fingerprint sign-in: register a passkey on a device confirmed with the 2FA code, sign in with it, manage the devices."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from ... import db, passkeys
from ... import security as sec
from ...i18n import t
from ..deps import back, check_csrf, config, page, require_admin, session, set_session_cookie

log = logging.getLogger("homeroster.passkeys")
router = APIRouter()


def _set_device_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(passkeys.DEVICE_COOKIE, token, max_age=passkeys.DEVICE_COOKIE_AGE,
                        **sec.cookie_kwargs(config(request).cookie_secure))


# ======================================================================= sign-in


def _login_page(request: Request, s: dict, passkey: dict, error: str | None = None, status: int = 200) -> HTMLResponse:
    options = {"challenge": passkeys.new_challenge(s), "rpId": passkeys.relying_party(request),
               "credential": passkey["credential_id"]}
    return page(request, "login_passkey.html", s, options=options, error=error, status=status)


@router.get("/login/passkey", response_class=HTMLResponse)
async def login_passkey_page(request: Request):
    s = session(request)
    if not s or s["stage"] != "totp":
        return RedirectResponse("/login", 303)
    passkey = passkeys.for_device(request)
    if not passkey:
        return RedirectResponse("/login/code", 303)
    return _login_page(request, s, passkey)


@router.post("/login/passkey")
async def login_passkey_submit(request: Request, csrf: str = Form(""), credential_id: str = Form(""),
                               client_data: str = Form(""), authenticator_data: str = Form(""), signature: str = Form("")):
    s = session(request)
    ip = sec.client_ip(request, config(request).trusted_proxies)
    if not s or s["stage"] != "totp" or not sec.check_csrf(s, csrf):
        return RedirectResponse("/login", 303)
    passkey = passkeys.for_device(request)
    if not passkey:
        return RedirectResponse("/login/code", 303)
    if sec.too_many_failures(ip):
        return _login_page(request, s, passkey, t("auth.too_many_attempts"), 429)
    challenge = passkeys.take_challenge(s)
    try:
        if credential_id.strip() != passkey["credential_id"]:
            raise passkeys.PasskeyError("another credential")
        count = passkeys.verify_assertion(passkey, client_data=client_data, authenticator_data=authenticator_data,
                                          signature=signature, challenge=challenge, rp_id=passkeys.relying_party(request))
    except (passkeys.PasskeyError, ValueError, KeyError) as e:
        log.warning("Fingerprint sign-in refused from %s: %s", ip, e)
        sec.record_failure(ip)
        db.audit("login_failed", passkey["name"], ip, ok=False)
        return _login_page(request, s, passkey, t("passkey.failed"), 401)
    passkeys.mark_used(passkey["id"], count)
    sec.clear_failures(ip)
    db.audit("login_passkey", passkey["name"], ip)
    response = RedirectResponse("/people", 303)
    set_session_cookie(request, response, sec.promote_session(s))
    _set_device_cookie(request, response, request.cookies[passkeys.DEVICE_COOKIE])   # keep it for another 400 days
    return response


# ======================================================================= registration


@router.get("/passkey/offer", response_class=HTMLResponse)
async def passkey_offer(request: Request):
    """Right after the 2FA code: "Sign in with your fingerprint next time?" (the browser says if it can)."""
    s = require_admin(request)
    if passkeys.for_device(request):
        return RedirectResponse("/people", 303)
    if not passkeys.code_is_fresh(s):
        return back("/settings", t("passkey.code_expired"), "warn")
    admin = db.one("SELECT username FROM admin WHERE id = 1")
    rp_id = passkeys.relying_party(request)
    options = {"challenge": passkeys.new_challenge(s), "rpId": rp_id, "user": admin["username"],
               "userId": passkeys.b64url(passkeys.USER_HANDLE), "rpName": f"HomeRoster ({config(request).owner})",
               "exclude": [p["credential_id"] for p in passkeys.all_passkeys() if p["rp_id"] == rp_id]}
    device = passkeys.device_name(request.headers.get("user-agent", ""))
    return page(request, "passkey_offer.html", s, options=options, device=device)


@router.post("/passkey/register")
async def passkey_register(request: Request, csrf: str = Form(""), credential_id: str = Form(""),
                           client_data: str = Form(""), attestation_object: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    if not passkeys.code_is_fresh(s):
        return back("/settings", t("passkey.code_expired"), "warn")
    rp_id = passkeys.relying_party(request)
    try:
        new = passkeys.verify_registration(client_data=client_data, attestation_object=attestation_object,
                                           credential_id=credential_id, challenge=passkeys.take_challenge(s), rp_id=rp_id)
    except (passkeys.PasskeyError, ValueError, KeyError) as e:
        log.warning("Passkey registration refused: %s", e)
        return back("/settings", t("passkey.register_failed"), "error")
    if db.one("SELECT 1 FROM passkeys WHERE credential_id = ?", (new.credential_id,)):
        return back("/settings", t("passkey.register_failed"), "error")
    name = passkeys.device_name(request.headers.get("user-agent", ""))
    token = passkeys.save(new, rp_id, name)
    db.audit("passkey_added", name)
    response = back("/people", t("passkey.registered"))
    _set_device_cookie(request, response, token)
    return response


# ======================================================================= Settings


@router.post("/settings/passkeys/add")
async def passkey_add(request: Request, csrf: str = Form(""), code: str = Form("")):
    """From Settings: a fresh 2FA code first, then the same registration as after signing in."""
    s = require_admin(request)
    check_csrf(s, csrf)
    if not sec.verify_totp(code):
        return back("/settings", t("auth.code_wrong"), "error")
    sec.mark_code_typed(s)
    return RedirectResponse("/passkey/offer", 303)


@router.post("/settings/passkeys/{passkey_id}/delete")
async def passkey_delete(request: Request, passkey_id: int, csrf: str = Form("")):
    s = require_admin(request)
    check_csrf(s, csrf)
    name = passkeys.delete(passkey_id)
    if name is not None:
        db.audit("passkey_removed", name)
    return back("/settings", t("passkey.removed"))
