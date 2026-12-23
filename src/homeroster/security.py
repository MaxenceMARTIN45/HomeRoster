"""Security: admin password (argon2), two-factor authentication (TOTP), sessions, CSRF and brute-force protection."""

from __future__ import annotations

import functools
import hashlib
import hmac
import secrets
import time
from pathlib import Path

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Request

from . import db
from .i18n import current_language, normalize, t

_hasher = PasswordHasher()
WORDS_DIR = Path(__file__).parent / "words"

SESSION_COOKIE = "homeroster_session"
MAX_FAILURES = 5             # failed attempts allowed...
FAILURE_WINDOW = 15 * 60     # ...per 15-minute window and per IP
PENDING_SESSION_TTL = 5 * 60  # a half-finished sign-in expires after 5 minutes
MIN_ADMIN_PASSWORD = 12
MIN_USER_PASSWORD = 10


# ---------------------------------------------------------------- passwords


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


@functools.cache
def password_words(lang: str) -> tuple[str, ...]:
    """The words of generated passwords in a language (``words/``), English for those without a list."""
    path = WORDS_DIR / f"{lang}.txt"
    return tuple((path if path.is_file() else WORDS_DIR / "en.txt").read_text(encoding="ascii").split())


def generate_password(lang: str | None = None) -> str:
    """A password easy to read out loud and to remember: ``Tiger-482-Lamp-Orchard-307-Cloud``.

    Four words out of 12,000 and two numbers (100 to 999), never side by side, all drawn with ``secrets``: 2^77 equally
    likely passwords, for someone who knows this code and the word lists.
    """
    words = password_words(normalize(lang) if lang else current_language())
    parts = [secrets.choice(words).capitalize() for _ in range(4)]
    # Two different gaps among the five around the words: the numbers never touch, and each of the 10 pairs is as likely.
    for gap in sorted(secrets.SystemRandom().sample(range(5), 2), reverse=True):
        parts.insert(gap, str(secrets.randbelow(900) + 100))
    return "-".join(parts)


def password_problem(password: str, minimum: int = MIN_USER_PASSWORD) -> str | None:
    if len(password) < minimum:
        return t("password.too_short", min=minimum)
    if len(set(password)) < 5:
        return t("password.too_repetitive")
    return None


# ---------------------------------------------------------------- two-factor authentication


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, username: str, issuer: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer)


def verify_totp(code: str, *, secret: str | None = None, consume: bool = True) -> bool:
    """Check a 6-digit code. A code that was already used is rejected (replay protection)."""
    code = (code or "").replace(" ", "")
    if not code.isdigit() or len(code) != 6:
        return False
    admin = db.one("SELECT * FROM admin WHERE id = 1")
    if secret is None:
        if not admin:
            return False
        secret = admin["totp_secret"]
    totp = pyotp.TOTP(secret)
    now = int(time.time())
    last = admin["last_totp_step"] if admin else 0
    for offset in (-1, 0, 1):  # tolerate 30 s of clock drift
        step = now // 30 + offset
        if step <= last:
            continue
        if hmac.compare_digest(totp.at(step * 30), code):
            if consume and admin:
                db.run("UPDATE admin SET last_totp_step = ? WHERE id = 1", (step,))
            return True
    return False


#: How long a checked code stays good for the action it was checked for (the deletion's 10-second countdown).
CONFIRMATION_TTL = 120


def issue_confirmation(scope: str) -> str:
    """A single-use token proving a fresh code was checked for ``scope`` (e.g. ``delete:12``)."""
    token = secrets.token_urlsafe(24)
    now = time.time()
    pending = {h: c for h, c in (db.kv_get("confirmations") or {}).items() if c["expires"] > now}
    pending[_hash_token(token)] = {"scope": scope, "expires": now + CONFIRMATION_TTL}
    db.kv_set("confirmations", pending)
    return token


def use_confirmation(token: str, scope: str) -> bool:
    """True once for a token issued for ``scope`` less than ``CONFIRMATION_TTL`` seconds ago."""
    pending = db.kv_get("confirmations") or {}
    found = pending.pop(_hash_token(token or ""), None)
    db.kv_set("confirmations", pending)
    return bool(found) and found["scope"] == scope and found["expires"] > time.time()


# ---------------------------------------------------------------- client IP and brute-force protection


def client_ip(request: Request, trusted_proxies: list[str]) -> str:
    """Real client IP. ``X-Real-IP`` is only trusted when the request comes from the reverse proxy."""
    peer = request.client.host if request.client else ""
    if peer in trusted_proxies:
        real = request.headers.get("x-real-ip", "").strip()
        if real:
            return real
    return peer


def too_many_failures(ip: str) -> bool:
    since = time.time() - FAILURE_WINDOW
    row = db.one("SELECT COUNT(*) AS n FROM login_failures WHERE ip = ? AND ts > ?", (ip, since))
    return bool(row and row["n"] >= MAX_FAILURES)


def record_failure(ip: str) -> None:
    db.run("INSERT INTO login_failures(ip, ts) VALUES(?, ?)", (ip, time.time()))
    db.run("DELETE FROM login_failures WHERE ts < ?", (time.time() - 24 * 3600,))


def clear_failures(ip: str) -> None:
    db.run("DELETE FROM login_failures WHERE ip = ?", (ip,))


# ---------------------------------------------------------------- sessions and CSRF


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(stage: str, ip: str, *, code_at: float = 0) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.run("INSERT INTO sessions(token_hash, csrf, stage, created_at, last_seen, ip, code_at) VALUES(?, ?, ?, ?, ?, ?, ?)",
           (_hash_token(token), secrets.token_urlsafe(24), stage, now, now, ip, code_at))
    return token


def get_session(request: Request, *, idle_minutes: int, max_hours: int) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    row = db.one("SELECT * FROM sessions WHERE token_hash = ?", (_hash_token(token),))
    if not row:
        return None
    now = time.time()
    idle_limit = idle_minutes * 60 if row["stage"] == "ok" else PENDING_SESSION_TTL
    if now - row["last_seen"] > idle_limit or now - row["created_at"] > max_hours * 3600:
        db.run("DELETE FROM sessions WHERE token_hash = ?", (row["token_hash"],))
        return None
    db.run("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (now, row["token_hash"]))
    return dict(row)


def promote_session(session: dict, *, with_code: bool = False) -> str:
    """Turn a half-finished session into a full one, with a new token (session fixation protection).

    ``with_code``: the 2FA code was just typed, so this device may register a passkey for a few minutes.
    """
    db.run("DELETE FROM sessions WHERE token_hash = ?", (session["token_hash"],))
    return create_session("ok", session.get("ip") or "", code_at=time.time() if with_code else 0)


def mark_code_typed(session: dict) -> None:
    db.run("UPDATE sessions SET code_at = ? WHERE token_hash = ?", (time.time(), session["token_hash"]))


def destroy_session(request: Request) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.run("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))


def destroy_all_sessions() -> None:
    db.run("DELETE FROM sessions")


def check_csrf(session: dict | None, token: str | None) -> bool:
    return bool(session and token and hmac.compare_digest(session["csrf"], token))


def cookie_kwargs(secure: bool) -> dict:
    return {"httponly": True, "secure": secure, "samesite": "strict", "path": "/"}
