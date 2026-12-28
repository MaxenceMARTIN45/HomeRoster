"""SQLite storage: admin, sessions, people, grants, linked accounts, erasures, jobs, announcements, activity log
and settings.

The passwords given to people are only stored encrypted (``accounts.password``, see ``vault.py``).
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
_path: str | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    username TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    totp_secret TEXT NOT NULL,
    totp_confirmed INTEGER NOT NULL DEFAULT 0,
    last_totp_step INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    csrf TEXT NOT NULL,
    stage TEXT NOT NULL,              -- 'setup', 'totp' (password ok, code expected) or 'ok'
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL,
    ip TEXT,
    code_at REAL NOT NULL DEFAULT 0,  -- when the 2FA code was last typed in this session (passkey registration)
    challenge TEXT NOT NULL DEFAULT ''  -- pending WebAuthn challenge, single use
);
CREATE TABLE IF NOT EXISTS passkeys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    credential_id TEXT NOT NULL UNIQUE,  -- base64url
    public_key TEXT NOT NULL,         -- JSON: {"alg": -7, "x", "y"} or {"alg": -257, "n", "e"}
    sign_count INTEGER NOT NULL DEFAULT 0,
    rp_id TEXT NOT NULL,              -- host name it was created for
    device_hash TEXT NOT NULL UNIQUE, -- sha256 of the homeroster_device cookie of the device holding it
    name TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    last_used REAL
);
CREATE TABLE IF NOT EXISTS login_failures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,        -- lowercase id, prefix of the device names "slug - device"
    display_name TEXT NOT NULL,       -- first name: what the apps show and the e-mails greet
    last_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'en',
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    app TEXT NOT NULL,
    PRIMARY KEY (person_id, app)
);
CREATE TABLE IF NOT EXISTS accounts (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    app TEXT NOT NULL,                -- app id from the configuration
    external_id TEXT NOT NULL,        -- id of the account inside the app
    login TEXT NOT NULL DEFAULT '',   -- what the person types to sign in
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL,
    password TEXT NOT NULL DEFAULT '',  -- encrypted (vault.py); '' = unknown
    PRIMARY KEY (person_id, app)
);
CREATE TABLE IF NOT EXISTS erasures (  -- app accounts of deleted people, until the app confirms they are gone
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    app TEXT NOT NULL,
    external_id TEXT NOT NULL,
    login TEXT NOT NULL DEFAULT '',
    linked INTEGER NOT NULL DEFAULT 1,  -- 0: external_id and login are the parent account's, look the account up
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    next_try REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    person_id INTEGER,
    steps TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'running',
    result TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    action TEXT NOT NULL,             -- translation key, e.g. 'person_created'
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    ok INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS announcements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,       -- of the form it was written in: submitted twice, it is only sent once
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,               -- light markup, see markup.py
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS announcement_recipients (  -- one row = one e-mail
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    announcement_id INTEGER NOT NULL REFERENCES announcements(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    language TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',  -- pending, sent or failed
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS announcement_drafts (  -- messages to finish or send later
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token TEXT NOT NULL UNIQUE,       -- becomes the announcement's: a draft opened in two tabs is only sent once
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    extra TEXT NOT NULL,              -- the other addresses, as typed
    people TEXT NOT NULL,             -- JSON list of person ids, or null: everybody, also those added meanwhile
    updated_at REAL NOT NULL,
    scheduled_at REAL NOT NULL DEFAULT 0,  -- when to send it by itself; 0 = never
    missed_at REAL NOT NULL DEFAULT 0,     -- the time it was scheduled for, when it could not be sent then
    language TEXT NOT NULL DEFAULT ''      -- of the admin who scheduled it, for the other addresses
);
CREATE TABLE IF NOT EXISTS announcement_templates (  -- the admin's own; the built-in ones are in core/announcements.py
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    subject TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS announcement_images (  -- pictures added in the editor, in the text as image:<id>
    id TEXT PRIMARY KEY,              -- start of the sha256 of the data
    data BLOB NOT NULL,
    added_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

SCHEMA_VERSION = 8
#: Columns added after a table was first created: (table, column, definition). Applied on start when missing.
MIGRATIONS = (("people", "last_name", "TEXT NOT NULL DEFAULT ''"),
              ("sessions", "code_at", "REAL NOT NULL DEFAULT 0"),
              ("sessions", "challenge", "TEXT NOT NULL DEFAULT ''"),
              ("accounts", "password", "TEXT NOT NULL DEFAULT ''"),
              ("announcement_drafts", "scheduled_at", "REAL NOT NULL DEFAULT 0"),
              ("announcement_drafts", "missed_at", "REAL NOT NULL DEFAULT 0"),
              ("announcement_drafts", "language", "TEXT NOT NULL DEFAULT ''"))


def connect(path: str) -> sqlite3.Connection:
    """Open (or reopen) the database. Called at startup and by the tests."""
    global _conn, _path
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            _conn.execute("PRAGMA journal_mode = WAL")
        _conn.executescript(SCHEMA)
        for table, column, definition in MIGRATIONS:
            if column not in {row["name"] for row in _conn.execute(f"PRAGMA table_info({table})")}:
                _conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        _conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        _path = path
    return _conn


def directory() -> str:
    """The data directory: where the open database is."""
    return os.path.dirname(os.path.abspath(_path or ""))


def _db() -> sqlite3.Connection:
    if _conn is None:
        raise RuntimeError("database not connected (call db.connect first)")
    return _conn


def query(sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
    with _lock:
        return _db().execute(sql, params).fetchall()


def one(sql: str, params: tuple | list = ()) -> sqlite3.Row | None:
    with _lock:
        return _db().execute(sql, params).fetchone()


def run(sql: str, params: tuple | list = ()) -> int:
    with _lock:
        cur = _db().execute(sql, params)
        return cur.lastrowid or cur.rowcount


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    with _lock:
        conn = _db()
        conn.execute("BEGIN")
        try:
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise


# ---------------------------------------------------------------- key/value settings and activity log


def kv_get(key: str, default: Any = None) -> Any:
    row = one("SELECT value FROM kv WHERE key = ?", (key,))
    return json.loads(row["value"]) if row else default


def kv_set(key: str, value: Any) -> None:
    run("INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)))


def audit(action: str, target: str = "", detail: str = "", ok: bool = True) -> None:
    """Activity log. NEVER put a password or a key in it."""
    run("INSERT INTO audit(ts, action, target, detail, ok) VALUES(?, ?, ?, ?, ?)",
        (time.time(), action, target, detail[:500], 1 if ok else 0))


# ---------------------------------------------------------------- people


def create_person(slug: str, display_name: str, email: str = "", language: str = "en", is_admin: bool = False,
                  last_name: str = "") -> int:
    now = time.time()
    return run("INSERT INTO people(slug, display_name, last_name, email, language, is_admin, created_at, updated_at) "
               "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
               (slug, display_name, last_name, email, language, 1 if is_admin else 0, now, now))


def person_by_id(pid: int) -> sqlite3.Row | None:
    return one("SELECT * FROM people WHERE id = ?", (pid,))


def person_by_slug(slug: str) -> sqlite3.Row | None:
    return one("SELECT * FROM people WHERE slug = ?", (slug,))


def people() -> list[sqlite3.Row]:
    return query("SELECT * FROM people ORDER BY is_admin DESC, display_name COLLATE NOCASE, last_name COLLATE NOCASE")


def grants_of(pid: int) -> set[str]:
    return {r["app"] for r in query("SELECT app FROM grants WHERE person_id = ?", (pid,))}


def set_grants(pid: int, apps: set[str]) -> None:
    with transaction() as conn:
        conn.execute("DELETE FROM grants WHERE person_id = ?", (pid,))
        for app in sorted(apps):
            conn.execute("INSERT INTO grants(person_id, app) VALUES(?, ?)", (pid, app))
        conn.execute("UPDATE people SET updated_at = ? WHERE id = ?", (time.time(), pid))


def accounts_of(pid: int) -> dict[str, sqlite3.Row]:
    return {r["app"]: r for r in query("SELECT * FROM accounts WHERE person_id = ?", (pid,))}


def link_account(pid: int, app: str, external_id: str, login: str, status: str = "active") -> None:
    run("""INSERT INTO accounts(person_id, app, external_id, login, status, created_at) VALUES(?, ?, ?, ?, ?, ?)
           ON CONFLICT(person_id, app) DO UPDATE SET
               password = CASE WHEN external_id = excluded.external_id THEN password ELSE '' END,
               external_id = excluded.external_id, login = excluded.login, status = excluded.status""",
        (pid, app, str(external_id), login, status, time.time()))
    # The account belongs to somebody (again): a pending erasure must never delete it.
    run("DELETE FROM erasures WHERE app = ? AND external_id = ?", (app, str(external_id)))


def set_account_password(pid: int, app: str, encrypted: str) -> None:
    run("UPDATE accounts SET password = ? WHERE person_id = ? AND app = ?", (encrypted, pid, app))


def set_account_status(pid: int, app: str, status: str) -> None:
    run("UPDATE accounts SET status = ? WHERE person_id = ? AND app = ?", (status, pid, app))


# ---------------------------------------------------------------- erasures (accounts of deleted people)


def delete_person(pid: int, erasures: list[tuple[str, str, str, bool]], first_retry: float) -> list[int]:
    """Forget the person and remember, in the same transaction, the accounts left to erase:
    (app, external id, login, linked). Returns the ids of the erasures."""
    now = time.time()
    with transaction() as conn:
        person = conn.execute("SELECT slug, display_name FROM people WHERE id = ?", (pid,)).fetchone()
        ids = [conn.execute("INSERT INTO erasures(slug, name, app, external_id, login, linked, created_at, next_try) "
                            "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
                            (person["slug"], person["display_name"], app, external_id, login, int(linked), now,
                             now + first_retry)).lastrowid
               for app, external_id, login, linked in erasures]
        conn.execute("DELETE FROM people WHERE id = ?", (pid,))
    return ids


def erasures() -> list[sqlite3.Row]:
    return query("SELECT * FROM erasures ORDER BY id")


def erasure(erasure_id: int) -> sqlite3.Row | None:
    return one("SELECT * FROM erasures WHERE id = ?", (erasure_id,))


def erasure_failed(erasure_id: int, error: str, delay: float) -> None:
    run("UPDATE erasures SET attempts = attempts + 1, error = ?, next_try = ? WHERE id = ?",
        (error[:500], time.time() + delay, erasure_id))


def erasure_done(erasure_id: int) -> None:
    run("DELETE FROM erasures WHERE id = ?", (erasure_id,))


# ---------------------------------------------------------------- jobs (live creation progress)


def job_create(job_id: str, kind: str, person_id: int | None, steps: list[dict]) -> None:
    run("INSERT INTO jobs(id, kind, person_id, steps, status, created_at) VALUES(?, ?, ?, ?, 'running', ?)",
        (job_id, kind, person_id, json.dumps(steps), time.time()))


def job_update(job_id: str, *, steps: list[dict] | None = None, status: str | None = None,
               result: dict | None = None) -> None:
    sets, params = [], []
    if steps is not None:
        sets.append("steps = ?")
        params.append(json.dumps(steps))
    if status is not None:
        sets.append("status = ?")
        params.append(status)
        if status != "running":
            sets.append("finished_at = ?")
            params.append(time.time())
    if result is not None:
        sets.append("result = ?")
        params.append(json.dumps(result))
    if sets:
        params.append(job_id)
        run(f"UPDATE jobs SET {', '.join(sets)} WHERE id = ?", params)


def job_get(job_id: str) -> dict | None:
    row = one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if not row:
        return None
    job = dict(row)
    job["steps"] = json.loads(job["steps"])
    job["result"] = json.loads(job["result"])
    return job


# ---------------------------------------------------------------- announcements (messages to the people)


def create_announcement(token: str, kind: str, subject: str, body: str,
                        recipients: list[tuple[str, str, str]]) -> int | None:
    """``recipients``: (name, e-mail, language). None when this form was already submitted. Its draft, if any, is over."""
    with transaction() as conn:
        if conn.execute("SELECT 1 FROM announcements WHERE token = ?", (token,)).fetchone():
            return None
        aid = conn.execute("INSERT INTO announcements(token, kind, subject, body, created_at) VALUES(?, ?, ?, ?, ?)",
                           (token, kind, subject, body, time.time())).lastrowid
        conn.executemany("INSERT INTO announcement_recipients(announcement_id, name, email, language) VALUES(?, ?, ?, ?)",
                         [(aid, *recipient) for recipient in recipients])
        conn.execute("DELETE FROM announcement_drafts WHERE token = ?", (token,))
    return aid


def announcements() -> list[sqlite3.Row]:
    return query("""SELECT a.*, COUNT(r.id) AS total, COALESCE(SUM(r.status = 'sent'), 0) AS sent FROM announcements a
                    LEFT JOIN announcement_recipients r ON r.announcement_id = a.id GROUP BY a.id ORDER BY a.id DESC""")


def announcement(announcement_id: int) -> sqlite3.Row | None:
    return one("SELECT * FROM announcements WHERE id = ?", (announcement_id,))


def announcement_recipients(announcement_id: int) -> list[sqlite3.Row]:
    return query("SELECT * FROM announcement_recipients WHERE announcement_id = ? ORDER BY id", (announcement_id,))


def set_recipient_status(recipient_id: int, status: str, error: str = "") -> None:
    run("UPDATE announcement_recipients SET status = ?, error = ? WHERE id = ?", (status, error[:500], recipient_id))


def add_image(data: bytes) -> str:
    """Store a picture and return its id. Those no message uses are forgotten after a month (it may be an unsaved one)."""
    image_id, now = hashlib.sha256(data).hexdigest()[:20], time.time()
    run("INSERT INTO announcement_images(id, data, added_at) VALUES(?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET added_at = excluded.added_at", (image_id, data, now))
    run("DELETE FROM announcement_images WHERE added_at < ? AND NOT EXISTS "
        "(SELECT 1 FROM (SELECT body FROM announcements UNION ALL SELECT body FROM announcement_drafts "
        "UNION ALL SELECT body FROM announcement_templates) WHERE instr(body, 'image:' || announcement_images.id))",
        (now - 30 * 86400,))
    return image_id


def image(image_id: str) -> bytes | None:
    row = one("SELECT data FROM announcement_images WHERE id = ?", (image_id,))
    return row["data"] if row else None


def delete_announcement(announcement_id: int) -> None:
    run("DELETE FROM announcements WHERE id = ?", (announcement_id,))


def save_draft(token: str, kind: str, subject: str, body: str, extra: str, people: set[int] | None,
               scheduled_at: float = 0, language: str = "") -> int | None:
    """Create or update the draft of the form ``token``. None when that form was already sent. Without ``scheduled_at``,
    a draft that was scheduled no longer is."""
    with transaction() as conn:
        if conn.execute("SELECT 1 FROM announcements WHERE token = ?", (token,)).fetchone():
            return None
        conn.execute("INSERT INTO announcement_drafts(token, kind, subject, body, extra, people, updated_at, "
                     "scheduled_at, language) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?) "
                     "ON CONFLICT(token) DO UPDATE SET kind = excluded.kind, subject = excluded.subject, "
                     "body = excluded.body, extra = excluded.extra, people = excluded.people, "
                     "updated_at = excluded.updated_at, scheduled_at = excluded.scheduled_at, language = excluded.language, "
                     "missed_at = 0",
                     (token, kind, subject, body, extra, json.dumps(None if people is None else sorted(people)), time.time(),
                      scheduled_at, language))
        return conn.execute("SELECT id FROM announcement_drafts WHERE token = ?", (token,)).fetchone()["id"]


def drafts() -> list[sqlite3.Row]:
    return query("SELECT * FROM announcement_drafts ORDER BY updated_at DESC")


def due_draft(now: float) -> sqlite3.Row | None:
    """The next scheduled message whose time has come."""
    return one("SELECT * FROM announcement_drafts WHERE scheduled_at > 0 AND scheduled_at <= ? ORDER BY scheduled_at, id", (now,))


def miss_draft(draft_id: int) -> None:
    run("UPDATE announcement_drafts SET missed_at = scheduled_at, scheduled_at = 0 WHERE id = ?", (draft_id,))


def draft(draft_id: int) -> sqlite3.Row | None:
    return one("SELECT * FROM announcement_drafts WHERE id = ?", (draft_id,))


def draft_by_token(token: str) -> sqlite3.Row | None:
    return one("SELECT * FROM announcement_drafts WHERE token = ?", (token,))


def delete_draft(draft_id: int) -> None:
    run("DELETE FROM announcement_drafts WHERE id = ?", (draft_id,))


def add_template(name: str, kind: str, subject: str, body: str) -> None:
    run("INSERT INTO announcement_templates(name, kind, subject, body) VALUES(?, ?, ?, ?)", (name, kind, subject, body))


def templates() -> list[sqlite3.Row]:
    return query("SELECT * FROM announcement_templates ORDER BY name COLLATE NOCASE, id")


def template(template_id: int) -> sqlite3.Row | None:
    return one("SELECT * FROM announcement_templates WHERE id = ?", (template_id,))


def update_template(template_id: int, name: str, kind: str, subject: str, body: str) -> None:
    run("UPDATE announcement_templates SET name = ?, kind = ?, subject = ?, body = ? WHERE id = ?",
        (name, kind, subject, body, template_id))


def delete_template(template_id: int) -> None:
    run("DELETE FROM announcement_templates WHERE id = ?", (template_id,))
