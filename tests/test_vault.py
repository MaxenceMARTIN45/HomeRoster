"""The person page shows the password again: encrypted at rest, fetched on a click, never in the page itself."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import pytest

from homeroster import db, vault
from test_web import _client, _csrf, _setup

PASSWORD, OTHER = "Tiger-Lamp-42-Orchard", "Storm-Peony-77-Moon"


@pytest.fixture()
def julia(roster, homelab, run) -> int:
    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("julia", "Julia", "julia@example.com")
    for app in ("seerr", "immich"):                                       # Seerr creates the Jellyfin account
        run(roster.ensure_account(pid, app, PASSWORD))
    return pid


def test_one_entry_per_password(roster, julia, run):
    [entry] = roster.known_passwords(julia)
    assert entry["password"] == PASSWORD and set(entry["apps"]) == {"Jellyfin", "Seerr", "Immich"}
    run(roster.reset_password(julia, ["immich"], OTHER))
    entries = {e["password"]: set(e["apps"]) for e in roster.known_passwords(julia)}
    assert entries == {PASSWORD: {"Jellyfin", "Seerr"}, OTHER: {"Immich"}}


def test_a_refused_reset_keeps_the_password_that_works(roster, homelab, julia, run):
    homelab.down.add("immich.test")
    assert not run(roster.reset_password(julia, ["immich"], OTHER))[0]["ok"]
    assert vault.recall(julia)["immich"] == PASSWORD


def test_encrypted_with_a_key_outside_the_database(roster, julia, tmp_path):
    for file in tmp_path.glob("homeroster.db*"):
        assert PASSWORD.encode() not in file.read_bytes()
    key = tmp_path / vault.KEY_FILE
    assert key.read_bytes() not in b"".join(f.read_bytes() for f in tmp_path.glob("homeroster.db*"))
    if os.name == "posix":
        assert key.stat().st_mode & 0o777 == 0o600


def test_a_lost_or_replaced_key_only_makes_them_unknown(roster, julia, run, tmp_path):
    key: Path = tmp_path / vault.KEY_FILE
    key.unlink()
    assert roster.known_passwords(julia) == []
    run(roster.reset_password(julia, ["immich"], OTHER))                  # a new key: only what it encrypted
    assert vault.recall(julia) == {"immich": OTHER}
    key.write_bytes(b"damaged")
    assert roster.known_passwords(julia) == []
    run(roster.reset_password(julia, ["immich"], PASSWORD))               # the app is still updated
    assert db.accounts_of(julia)["immich"]["password"] == ""


def test_linking_another_account_forgets_the_password(roster, julia):
    account = db.accounts_of(julia)["immich"]
    db.link_account(julia, "immich", account["external_id"], account["login"])
    assert "immich" in vault.recall(julia)
    db.link_account(julia, "immich", "someone-else", "x")
    assert "immich" not in vault.recall(julia)


def test_a_database_from_before_is_upgraded(tmp_path):
    path = str(tmp_path / "old.db")
    with sqlite3.connect(path) as old:
        old.execute("CREATE TABLE accounts (person_id INTEGER, app TEXT, external_id TEXT, login TEXT, status TEXT, "
                    "created_at REAL, PRIMARY KEY (person_id, app))")
        old.execute("INSERT INTO accounts VALUES (1, 'immich', 'im-1', 'sam', 'active', 0)")
    old.close()
    db.connect(path)
    assert db.accounts_of(1)["immich"]["password"] == "" and vault.recall(1) == {}


def test_shown_on_a_click_only(roster, julia):
    with _client(roster) as client:
        url = f"/people/{julia}/password/show"
        assert PASSWORD not in client.post(url, data={"app": "jellyfin"}).text                  # signed out
        _setup(client)
        text = client.get(f"/people/{julia}").text
        assert "data-secret-show" in text and "data-secret-copy" in text and PASSWORD not in text
        assert PASSWORD not in client.post(url, data={"csrf": "forged", "app": "jellyfin"}).text
        assert db.one("SELECT * FROM audit WHERE action = 'password_shown'") is None
        answer = client.post(url, data={"csrf": _csrf(text), "app": "jellyfin"})
        assert answer.json() == {"password": PASSWORD} and answer.headers["cache-control"] == "no-store"
        assert client.post(url, data={"csrf": _csrf(text), "app": "nope"}).status_code == 404
        shown = db.query("SELECT * FROM audit WHERE action = 'password_shown'")
        assert len(shown) == 1 and shown[0]["target"] == "julia" and PASSWORD not in shown[0]["detail"]
        sam = db.create_person("sam", "Sam")
        text = client.get(f"/people/{sam}").text
        assert "data-secret-show" not in text and "Password unknown" in text


def test_emailed_on_a_click_only(roster, homelab, julia):
    with _client(roster) as client:
        url = f"/people/{julia}/password/email"
        client.post(url, data={"app": "jellyfin"})                                              # signed out
        _setup(client)
        text = client.get(f"/people/{julia}").text
        assert url in text
        client.post(url, data={"csrf": "forged", "app": "jellyfin"})
        client.post(url, data={"csrf": _csrf(text), "app": "nope"})
        assert not homelab.mails
        assert "sent to julia@example.com" in client.post(url, data={"csrf": _csrf(text), "app": "jellyfin"}).text
        [mail] = homelab.mails
        assert mail["To"] == "julia@example.com" and mail["Subject"] == "Your password"
        assert all(PASSWORD in mail.get_body((kind,)).get_content() for kind in ("html", "plain"))
        [sent] = db.query("SELECT * FROM audit WHERE action = 'password_sent'")
        assert sent["target"] == "julia" and PASSWORD not in sent["detail"]
        db.run("UPDATE people SET email = '' WHERE id = ?", (julia,))
        assert url not in client.get(f"/people/{julia}").text                                   # greyed out


def test_password_email_names_only_the_apps_they_can_use(roster, homelab, julia, run):
    def text() -> str:
        run(roster.send_password(julia, "jellyfin"))
        return homelab.mails[-1].get_body(("plain",)).get_content()

    db.set_grants(julia, {"jellyfin", "immich"})                          # a Seerr account, but no access to it
    assert "for Jellyfin, Immich." in text()
    db.set_grants(julia, {"jellyfin", "seerr", "immich"})
    assert "for Jellyfin, Seerr, Immich." in text()
    db.set_grants(julia, {"jellyfin", "seerr", "openwebui"})              # access, but no Open WebUI account
    assert "for Jellyfin, Seerr." in text()
    run(roster.reset_password(julia, ["immich"], OTHER))
    db.set_grants(julia, {"jellyfin", "immich"})
    assert "for Jellyfin." in text()                                      # Immich has another password
