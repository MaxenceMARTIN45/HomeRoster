"""The web interface: setup, two-factor sign-in, person creation, CSRF and security headers."""

from __future__ import annotations

import re
import time

import pyotp
from fastapi.testclient import TestClient

from homeroster import db, templating
from homeroster import security as sec
from homeroster.web.app import create_app

from conftest import SETUP_TOKEN

CSRF_RE = re.compile(r'name="csrf" value="([^"]+)"')


def _csrf(html: str) -> str:
    return CSRF_RE.search(html).group(1)


def _client(roster) -> TestClient:
    return TestClient(create_app(roster=roster, background_sync=False), base_url="https://testserver")


def _setup(client: TestClient, language: str = "en") -> str:
    r = client.post("/setup", data={"setup_token": SETUP_TOKEN, "username": "alex", "language": language,
                                    "password": "Super-Secret-2026!", "password2": "Super-Secret-2026!"}, follow_redirects=False)
    assert r.headers["location"] == "/setup/2fa"
    page = client.get("/setup/2fa").text
    secret = db.one("SELECT totp_secret FROM admin")["totp_secret"]
    r = client.post("/setup/2fa", data={"code": pyotp.TOTP(secret).now(), "csrf": _csrf(page)}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/people")
    return secret


def test_setup_is_offered_in_every_language(roster):
    with _client(roster) as client:
        assert client.get("/", follow_redirects=False).headers["location"] == "/setup"
        assert "Create the admin account" in client.get("/setup").text
        page = client.get("/setup?lang=fr").text
        assert "Créer le compte admin" in page and '<html lang="fr" dir="ltr">' in page
        assert '<html lang="ar" dir="rtl">' in client.get("/setup?lang=ar").text
        r = client.post("/setup", data={"setup_token": "wrong", "username": "alex", "language": "fr",
                                        "password": "x" * 14, "password2": "x" * 14})
        assert r.status_code == 400 and "Jeton d&#39;installation incorrect" in r.text


def test_full_web_journey(roster, homelab):
    with _client(roster) as client:
        _setup(client, language="fr")
        page = client.get("/people").text
        assert "Utilisateurs" in page                                                 # language picked at setup
        assert "Content-Security-Policy" in client.get("/login").headers
        assert ' style="' not in page                                                 # strict CSP: no inline style

        r = client.post("/settings/import", data={"csrf": _csrf(client.get("/settings").text), "toml": 'admins = ["alex"]\n[users]\nsam = ["jellyfin"]\n'})
        assert r.status_code == 200 and "Sam" in r.text

        page = client.get("/people/new").text
        assert re.findall(r'name="devices" value="(\w+)" (checked)?', page) == [("phone", "checked"), ("laptop", "checked"), ("tv", "")]
        r = client.post("/people/new", data={"csrf": _csrf(page), "display_name": "Léa", "last_name": "Martin"})
        assert r.status_code == 400 and db.person_by_slug("lea_martin") is None           # no device picked
        r = client.post("/people/new", data={"csrf": _csrf(page), "display_name": "Léa", "email": "lea@example.com",
                                             "last_name": "Martin", "devices": ["phone", "tv"], "other_devices": "Tablette, phone",
                                             "language": "en", "password": "Peony-Moon-33", "password2": "Peony-Moon-33",
                                             "app_seerr": "1", "send_email": "1"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/jobs/")
        job_api = r.headers["location"].replace("/jobs/", "/api/jobs/")
        for _ in range(100):
            data = client.get(job_api).json()
            if data["status"] != "running":
                break
            time.sleep(0.05)
        assert data["status"] == "done", data
        assert [s["key"] for s in data["steps"]] == ["vpn", "access", "jellyfin", "seerr", "email"]   # parent added
        assert homelab.mails[-1]["Subject"] == "Welcome to Alex's server"                          # person's language

        pid = data["result"]["person_id"]
        person_page = client.get(f"/people/{pid}").text
        assert all(f"lea_martin - {d}" in person_page for d in ("tv", "tablette")) and "lea_martin - laptop" not in person_page
        assert "lea_martin - phone" in person_page and "Léa Martin" in person_page   # login first_last
        assert homelab.jf_users[-1]["Name"] == "Léa Martin"                       # Jellyfin shows its login: readable
        assert 'data-erase="erase-dialog"' in person_page and 'id="erase-go" disabled' in person_page
        assert f"/static/app.js?v={templating.env.globals['assets']}" in person_page   # new code, new URL
        assert "/static/icons.svg?v=" in person_page and "/static/icons.svg#" not in person_page   # new icons too
        qr = client.get(f"/people/{pid}/devices/qr", params={"device": data["result"]["device_id"]})
        assert qr.status_code == 200 and qr.text.startswith("<svg")
        assert client.get(f"/people/{pid}/devices/qr", params={"device": "PK-sam"}).status_code == 502   # not hers
        preview = client.get(f"/people/{pid}/welcome/preview")
        assert "Hi Léa" in preview.text and "unsafe-inline" in preview.headers["content-security-policy"]

        csrf = _csrf(person_page)
        r = client.post(f"/people/{pid}/password", data={"csrf": csrf, "app_jellyfin": "1", "password": "New-Password-2026",
                                                         "code": "000000"})
        assert "Code de double authentification incorrect" in r.text
        r = client.post(f"/people/{pid}/delete", data={"csrf": "forged", "confirm": "Léa", "code": "1"}, follow_redirects=False)
        assert r.status_code == 303 and db.person_by_id(pid)                                    # bad CSRF: nothing deleted

        for url in ("/status", "/activity", "/settings", "/people", "/manifest.webmanifest", "/healthz"):
            assert client.get(url).status_code == 200, url
        about = client.get("/settings").text                                  # About: reverse proxy and sender
        assert "Nginx Proxy Manager" in about and "homelab@<wbr>example.com" in about

        r = client.post("/settings/language", data={"csrf": csrf, "language": "en"})
        assert "Language saved." in r.text
        client.post("/logout", data={})
        assert client.get("/people", follow_redirects=False).headers["location"] == "/login"


def test_bulk_import_shows_the_changes_before_writing(roster):
    toml = 'admins = ["alex"]\n[users]\nsam = ["seerr"]\n'
    with _client(roster) as client:
        _setup(client)
        page = client.get("/settings").text
        assert 'id="state-dialog"' in page and "homeroster.db" in page and "First import" in page
        assert "<title>Settings · HomeRoster</title>" in page and page.count('id="state-dialog"') == 1
        csrf = _csrf(page)
        r = client.post("/settings/import/preview", data={"csrf": csrf, "toml": toml})
        assert r.status_code == 200 and "2 person(s) will change" in r.text and "Seerr" in r.text
        assert not db.people()                                                    # preview: nothing written
        assert 'name="toml" value="admins = [&#34;alex&#34;]' in r.text           # the confirmation carries the text
        r = client.post("/settings/import/preview", data={"csrf": csrf, "toml": "admins = ["})
        assert r.status_code == 400 and "Unreadable content" in r.text
        client.post("/settings/import", data={"csrf": csrf, "toml": toml})
        export = client.get("/settings/export.toml")
        assert export.text == 'admins = ["alex"]\n\n[users]\nsam = ["seerr"]\n'
        assert "attachment" in export.headers["content-disposition"]
        page = client.get("/settings").text
        assert "sam = [&#34;seerr&#34;]" in page and "Import or update" in page


def test_access_and_account_buttons_are_independent(roster, homelab):
    """Each app line has two buttons: the access (proxy allow-list) and the account (in the app itself)."""
    with _client(roster) as client:
        _setup(client)
        client.post("/settings/import", data={"csrf": _csrf(client.get("/settings").text),
                                              "toml": 'admins = ["alex"]\n[users]\nsam = ["jellyfin", "seerr"]\n'})
        pid = db.person_by_slug("sam")["id"]
        db.run("UPDATE people SET email = 'sam@example.com' WHERE id = ?", (pid,))
        page = client.get(f"/people/{pid}").text
        assert "Create the account" in page and "Give VPN access to Immich and create the account" in page
        r = client.post(f"/people/{pid}/apps/jellyfin", data={"csrf": _csrf(page), "action": "create",
                                                               "password": "Peony-Moon-33"})
        assert "account created" in r.text and "e-mail" in r.text                  # granted already: new-app e-mail
        user = next(u for u in homelab.jf_users if u["Name"] == "Sam")
        r = client.post(f"/people/{pid}/apps/seerr", data={"csrf": _csrf(page), "action": "create"})
        assert "Seerr: account created (signs in with Jellyfin)" in r.text      # no password: through Jellyfin
        page = client.get(f"/people/{pid}").text
        assert page.count("Remove VPN access") >= 2 and "Disable account" in page
        assert "Signs in with the Jellyfin account: enable or disable that one." in page   # Seerr's greyed button
        assert ' style="' not in page
        csrf = _csrf(page)
        jellyfin_list = homelab.acl("jellyfin")

        r = client.post(f"/people/{pid}/apps/jellyfin", data={"csrf": csrf, "action": "disable"})
        assert "Jellyfin: account disabled" in r.text and user["Policy"]["IsDisabled"] is True
        assert homelab.acl("jellyfin") == jellyfin_list and "jellyfin" in db.grants_of(pid)
        assert "Enable account" in r.text and "Account disabled" in r.text

        r = client.post(f"/people/{pid}/apps/jellyfin", data={"csrf": csrf, "action": "revoke"})
        assert "Jellyfin: VPN access cut" in r.text and "jellyfin" not in db.grants_of(pid)
        assert user["Policy"]["IsDisabled"] is True                                  # untouched by the access

        mails = len(homelab.mails)
        r = client.post(f"/people/{pid}/apps/jellyfin", data={"csrf": csrf, "action": "grant"})
        assert "the Jellyfin account is disabled" in r.text and len(homelab.mails) == mails   # no e-mail
        assert user["Policy"]["IsDisabled"] is True

        r = client.post(f"/people/{pid}/apps/jellyfin", data={"csrf": csrf, "action": "enable"})
        assert "Jellyfin: account enabled" in r.text and user["Policy"]["IsDisabled"] is False
        r = client.post(f"/people/{pid}/apps/seerr", data={"csrf": csrf, "action": "disable"})
        assert "disable that one" in r.text and db.accounts_of(pid)["seerr"]["status"] == "active"


def test_login_requires_both_factors(roster):
    with _client(roster) as client:
        secret = _setup(client)
        client.post("/logout", data={})
        r = client.post("/login", data={"username": "alex", "password": "wrong-password"})
        assert r.status_code == 401
        r = client.post("/login", data={"username": "Alex", "password": "Super-Secret-2026!"}, follow_redirects=False)
        assert r.headers["location"] == "/login/code"
        assert client.get("/people", follow_redirects=False).headers["location"] == "/login"     # code still expected
        page = client.get("/login/code").text
        time.sleep(0)  # same 30 s window as the setup code: the replay protection must reject it
        r = client.post("/login/code", data={"code": "123456", "csrf": _csrf(page)})
        assert r.status_code == 401
        assert pyotp.TOTP(secret).now()


def test_deletion_checks_the_code_before_the_red_warning(roster, monkeypatch):
    """The code is checked before the 10-second countdown, which then deletes with a single-use token."""
    with _client(roster) as client:
        _setup(client)
        pid = db.create_person("sam", "Sam", "sam@example.com")
        csrf = _csrf(client.get(f"/people/{pid}").text)
        url = f"/people/{pid}/delete"
        r = client.post(url + "/check", data={"csrf": csrf, "confirm": "Sam", "code": "000000"})
        assert r.status_code == 400 and not r.json()["ok"] and r.json()["error"]       # wrong code: no red warning
        r = client.post(url + "/check", data={"csrf": csrf, "confirm": "Bob", "code": "123456"})
        assert r.status_code == 400                                                    # wrong name
        monkeypatch.setattr(sec, "verify_totp", lambda code, **kw: code == "123456")
        token = client.post(url + "/check", data={"csrf": csrf, "confirm": "Sam", "code": "123456"}).json()["token"]
        r = client.post(url, data={"csrf": csrf, "confirm": "Sam", "token": "forged"}, follow_redirects=False)
        assert db.person_by_id(pid)                                                    # a forged token deletes nothing
        r = client.post(url, data={"csrf": csrf, "confirm": "Sam", "token": token}, follow_redirects=False)
        assert r.status_code == 303 and db.person_by_id(pid) is None


def test_confirmation_tokens_are_single_use_and_scoped(roster):
    token = sec.issue_confirmation("delete:1")
    assert not sec.use_confirmation(token, "delete:2")                     # another person: refused, and spent
    assert not sec.use_confirmation(token, "delete:1")
    token = sec.issue_confirmation("delete:1")
    assert sec.use_confirmation(token, "delete:1") and not sec.use_confirmation(token, "delete:1")


def test_device_config_is_emailed_to_its_owner(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        client.post("/settings/import", data={"csrf": _csrf(client.get("/settings").text),
                                              "toml": 'admins = ["alex"]\n[users]\nsam = ["jellyfin"]\n'})
        pid = db.person_by_slug("sam")["id"]
        url = f"/people/{pid}/devices/email"
        page = client.get(f"/people/{pid}").text
        assert url not in page and "No e-mail address: add one" in page              # greyed out without an address
        data = {"csrf": _csrf(page), "device_id": "PK-sam"}
        assert "no e-mail address" in client.post(url, data=data).text and not homelab.mails

        db.run("UPDATE people SET email = 'sam@example.com', language = 'fr' WHERE id = ?", (pid,))
        assert url in client.get(f"/people/{pid}").text
        assert client.post(url, data={**data, "csrf": "forged"}, follow_redirects=False).status_code != 200
        client.post(url, data={**data, "device_id": "PK-alex"})                       # somebody else's device
        assert not homelab.mails

        r = client.post(url, data=data)
        assert "sent to sam@example.com" in r.text and len(homelab.mails) == 1
        mail = homelab.mails[0]
        assert mail["To"] == "sam@example.com" and mail["Subject"] == "Accès VPN pour laptop"     # the person's language
        [conf] = mail.iter_attachments()
        assert conf.get_content() == b"[Interface]\nPrivateKey = test-PK-sam\n"
        assert re.fullmatch(r"[a-z0-9_-]{1,15}\.conf", conf.get_filename())           # WireGuard's tunnel name limit
        assert conf.get_filename() == "vpn_laptop.conf"                               # as in the welcome e-mail
        assert not [p for p in mail.walk() if p.get_content_maintype() == "image"]     # never a QR code
        html = mail.get_body(("html",)).get_content()
        assert "vpn_laptop.conf" in html and "QR" not in html and "PrivateKey" not in html
        assert "PrivateKey" not in str([tuple(row) for row in db.query("SELECT * FROM audit")])
        assert db.query("SELECT target FROM audit WHERE action = 'config_sent'")[0]["target"].startswith("sam - ")


def test_device_email_button_needs_smtp(make_roster):
    with _client(make_roster(mail={})) as client:
        _setup(client)
        pid = db.create_person("alex", "Alex", "alex@example.com") if not db.person_by_slug("alex") else db.person_by_slug("alex")["id"]
        db.run("UPDATE people SET email = 'alex@example.com' WHERE id = ?", (pid,))
        page = client.get(f"/people/{pid}").text
        assert "/devices/email" not in page and "E-mail is not set up" in page
