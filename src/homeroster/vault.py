"""The passwords the admin gave to people, encrypted so the person page can show them again.

Only the passwords HomeRoster itself sent to an app are kept, one per account (``accounts.password``): never the
admin's, nor one the person changed in the app. Encrypted with Fernet (AES-128-CBC + HMAC-SHA256); the key is a file
next to the database, ``<data>/passwords.key`` (0600), so a copy of the database alone reveals nothing. Whoever reads
the whole data directory can read the passwords. Without the key file they are simply unknown.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import db

log = logging.getLogger("homeroster")
KEY_FILE = "passwords.key"


def _key_path() -> Path:
    return Path(db.directory()) / KEY_FILE


def _cipher(*, create: bool = False) -> Fernet | None:
    path = _key_path()
    if create and not path.exists():
        try:
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(handle, "wb") as file:
                file.write(Fernet.generate_key())
    return Fernet(path.read_bytes()) if path.exists() else None


def remember(pid: int, app_id: str, password: str) -> None:
    """Keep the password just set on the account. Never fails: the account itself is fine without it."""
    try:
        cipher = _cipher(create=True)
        token = cipher.encrypt(password.encode()).decode() if cipher else ""
    except (OSError, ValueError) as e:
        log.warning("password not kept: %s unusable (%s)", KEY_FILE, e.__class__.__name__)
        token = ""  # not the previous one, which no longer works
    db.set_account_password(pid, app_id, token)


def recall(pid: int) -> dict[str, str]:
    """app id -> password, for the accounts whose password is known."""
    tokens = {app: row["password"] for app, row in db.accounts_of(pid).items() if row["password"]}
    if not tokens:
        return {}
    try:
        cipher = _cipher()
    except (OSError, ValueError):
        cipher = None
    known = {}
    for app, token in tokens.items():
        try:
            if cipher:
                known[app] = cipher.decrypt(token.encode()).decode()
        except InvalidToken:
            log.warning("password of %s unreadable: %s was replaced", app, KEY_FILE)
    return known
