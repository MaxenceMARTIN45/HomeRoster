"""End-to-end behaviour of the core against the fake homelab."""

from __future__ import annotations

import pytest

from homeroster import db, logos
from homeroster.config import Config
from homeroster.naming import is_tv, parse_device_name, person_slug, slugify
from homeroster.providers.apps.base import STATIC_APPS_DIR
from homeroster.providers.base import ServiceError

from fakes import CONFIG, PNG

STATIC = STATIC_APPS_DIR.parent


def test_naming_convention():
    assert slugify("Alice") == "alice"
    assert slugify("Jean-Luc") == "jean_luc"
    assert slugify("  Zoé Durand ") == "zoe_durand"
    assert parse_device_name("sam - laptop") == ("sam", "laptop")
    assert parse_device_name("Media Server") is None


def test_apps_are_ordered_parents_first(roster):
    assert list(roster.apps) == ["jellyfin", "seerr", "immich", "openwebui"]     # Seerr right after Jellyfin
    assert roster.site_for_host("ai.example.com") == "openwebui"
    assert roster.site_for_host("radarr.example.com") == "radarr"


def test_import_and_sync(roster, homelab, run):
    result = roster.import_toml('admins = ["alex"]\n[users]\nsam = ["jellyfin", "seerr", "immich", "radarr"]\n')
    assert result["created"] == ["alex", "sam"] and result["ignored"] == ["sam:radarr"]
    report = run(roster.sync_access(reason="test"))
    assert report["ok"], report
    assert homelab.acl("jellyfin") == ["10.8.0.2", "10.8.0.3", "10.8.0.4", "all"]
    assert homelab.acl("openwebui") == ["10.8.0.2", "10.8.0.3", "all"]      # matched through its hostname
    assert homelab.acl("radarr") == ["10.8.0.2", "10.8.0.3", "all"]         # unmanaged: admins only
    assert homelab.acl("roster") == ["10.8.0.2", "10.8.0.3", "all"]         # HomeRoster itself too
    assert all(h["access_list_id"] for h in homelab.hosts)
    assert any("Media Server" in w for w in report["warnings"])
    again = run(roster.sync_access(reason="test"))
    assert again["ok"] and again["changed"] == []                            # idempotent


def test_import_preview_writes_nothing_and_export_round_trips(roster):
    """The preview lists each change before anything is written; the export imports back without a change."""
    roster.import_toml('admins = ["alex"]\n[users]\nsam = ["jellyfin", "seerr"]\nlea = ["immich"]\n')
    text = roster.export_toml()
    assert text == 'admins = ["alex"]\n\n[users]\nlea = ["immich"]\nsam = ["jellyfin", "seerr"]\n'
    plan = roster.plan_import(text)
    assert plan["changes"] == [] and plan["unchanged"] == ["alex", "lea", "sam"]          # round trip: no change

    plan = roster.plan_import('admins = ["sam"]\n[users]\nsam = ["jellyfin", "immich"]\nzoe = ["radarr"]\n')
    sam, zoe = plan["changes"]
    assert (sam["slug"], sam["new"], sam["admin"], sam["was_admin"]) == ("sam", False, True, False)
    assert sam["added"] == ["immich"] and sam["removed"] == ["seerr"]
    assert zoe["new"] and zoe["apps"] == [] and plan["ignored"] == ["zoe:radarr"]
    assert plan["unchanged"] == [] and db.person_by_slug("zoe") is None                   # nothing written
    assert db.grants_of(db.person_by_slug("sam")["id"]) == {"jellyfin", "seerr"}

    with pytest.raises(ValueError):
        roster.plan_import('[users]\n"Bad Name" = ["jellyfin"]\n')
    with pytest.raises(ValueError):
        roster.plan_import('[users]\nsam = "jellyfin"\n')


def test_sync_refuses_without_admin_device(roster, homelab, run):
    roster.import_toml('[users]\nsam = ["jellyfin"]\n')
    report = run(roster.sync_access(reason="test"))
    assert not report["ok"] and "admin" in report["error"] and homelab.acls == []


def test_sync_refuses_when_vpn_is_down(roster, homelab, run):
    roster.import_toml('admins = ["alex"]\n')
    homelab.fail.add("wg.test")
    report = run(roster.sync_access(reason="test"))
    assert not report["ok"] and homelab.acls == []


def test_sync_without_people_does_nothing(roster, homelab, run):
    report = run(roster.sync_access(reason="test"))
    assert report.get("skipped") and homelab.calls == []


def test_full_creation_isolates_failures(roster, homelab, run):
    roster.import_toml('admins = ["alex"]\n')
    homelab.fail.add("immich.test")
    pid = db.create_person("riley", "Riley", "riley@example.com", "fr")
    apps = {"jellyfin", "seerr", "immich", "openwebui"}
    db.set_grants(pid, apps)
    db.job_create("j1", "creation", pid, roster.plan_steps(apps, True))
    run(roster.run_creation("j1", pid, "Tiger-Lamp-42-Orchard", apps, ["phone", "laptop"], True))
    job = db.job_get("j1")
    status = {s["key"]: s["status"] for s in job["steps"]}
    assert status == {"vpn": "ok", "access": "ok", "jellyfin": "ok", "immich": "error", "openwebui": "ok",
                      "seerr": "ok", "email": "ok"}
    assert job["status"] == "partial" and job["result"]["device_name"] == "riley - phone"
    assert set(db.accounts_of(pid)) == {"jellyfin", "seerr", "openwebui"}
    mail = homelab.mails[0]
    html = mail.get_body(("html",)).get_content()
    assert mail["Subject"] == "Bienvenue sur le serveur de Alex"                # the person's language
    assert "Salut Riley" in html and "Open WebUI" in html and "Tiger" not in html  # never the password
    # Logos are linked by their public URL, never attached (Gmail lists attached images as attachments).
    assert 'src="https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/jellyfin.png"' in html  # official icon
    assert 'src="https://cdn.jsdelivr.net/gh/MaxenceMARTIN45/HomeRoster@develop/src/homeroster/static/apps/seerr.png"' in html  # CDN miss: pictogram
    assert "cid:" not in html and not [p for p in mail.walk() if p.get_content_maintype() == "image"]
    assert "10.8.0.14" in homelab.acl("jellyfin") and "10.8.0.14" not in homelab.acl("radarr")


def _sam_with_jellyfin_and_seerr(roster, run) -> int:
    """Sam (device 10.8.0.4) may open Jellyfin and Seerr, and has both accounts (Seerr signs in through Jellyfin)."""
    roster.import_toml('admins = ["alex"]\n[users]\nsam = ["jellyfin", "seerr"]\n')
    pid = db.person_by_slug("sam")["id"]
    db.run("UPDATE people SET email = 'sam@example.com' WHERE id = ?", (pid,))
    run(roster.ensure_account(pid, "seerr", "Correct-Horse-12"))
    assert run(roster.sync_access(reason="test"))["ok"]
    return pid


def _audits(action: str) -> list[str]:
    return [r["target"] for r in db.query("SELECT target FROM audit WHERE action = ? ORDER BY id", (action,))]


def test_removing_access_keeps_the_account(roster, homelab, run):
    pid = _sam_with_jellyfin_and_seerr(roster, run)
    user = next(u for u in homelab.jf_users if u["Name"] == "Sam")
    assert "10.8.0.4" in homelab.acl("jellyfin")

    result = run(roster.revoke(pid, "jellyfin"))
    assert result["ok"] and "10.8.0.4" not in homelab.acl("jellyfin")          # the URL is closed at once
    assert "10.8.0.4" in homelab.acl("seerr")                                   # the other app untouched
    assert user["Policy"]["IsDisabled"] is False                                # the account is not touched
    assert db.accounts_of(pid)["jellyfin"]["status"] == "active" and roster.has_account(pid, "jellyfin")
    assert _audits("grant_removed") == ["sam → jellyfin"] and not _audits("account_disabled")

    # Giving it back only opens the URL again: the existing account is reused, not created twice.
    result = run(roster.grant(pid, "jellyfin"))
    assert result["ok"] and result["account"] == "active" and "10.8.0.4" in homelab.acl("jellyfin")
    assert len([u for u in homelab.jf_users if u["Name"] == "Sam"]) == 1


def test_disabling_the_account_keeps_the_access(roster, homelab, run):
    pid = _sam_with_jellyfin_and_seerr(roster, run)
    user = next(u for u in homelab.jf_users if u["Name"] == "Sam")
    lists = {site: homelab.acl(site) for site in ("jellyfin", "seerr", "immich", "radarr")}

    assert run(roster.set_account_enabled(pid, "jellyfin", False)) == "account disabled"
    assert user["Policy"]["IsDisabled"] is True and user in homelab.jf_users     # disabled, never deleted
    assert {site: homelab.acl(site) for site in lists} == lists                    # proxy allow-lists unchanged
    assert db.grants_of(pid) == {"jellyfin", "seerr"}
    assert run(roster.sync_access(reason="test"))["changed"] == []
    # Seerr signs in through Jellyfin: it cannot be used either, and says so.
    assert roster.account_state(pid, "jellyfin") == roster.account_state(pid, "seerr") == "disabled"
    assert not roster.has_account(pid, "seerr")
    assert _audits("account_disabled") == ["sam → jellyfin"] and not _audits("grant_removed")

    assert run(roster.set_account_enabled(pid, "jellyfin", True)) == "account enabled"
    assert user["Policy"]["IsDisabled"] is False and roster.account_state(pid, "seerr") == "active"
    assert {site: homelab.acl(site) for site in lists} == lists
    assert _audits("account_enabled") == ["sam → jellyfin"]


def test_giving_access_leaves_a_disabled_account_disabled(roster, homelab, run):
    pid = _sam_with_jellyfin_and_seerr(roster, run)
    user = next(u for u in homelab.jf_users if u["Name"] == "Sam")
    run(roster.set_account_enabled(pid, "jellyfin", False))
    run(roster.revoke(pid, "jellyfin"))
    result = run(roster.grant(pid, "jellyfin"))
    assert result["ok"] and result["account"] == "disabled" and "10.8.0.4" in homelab.acl("jellyfin")
    assert user["Policy"]["IsDisabled"] is True


def test_children_and_apps_that_cannot_disable(roster, homelab, run):
    pid = _sam_with_jellyfin_and_seerr(roster, run)
    # Seerr has no disabled state: its account follows Jellyfin's, and disabling it alone is refused.
    assert roster.signs_in_through("seerr") == "jellyfin" and not roster.can_disable("seerr")
    with pytest.raises(ServiceError, match="Jellyfin"):
        run(roster.set_account_enabled(pid, "seerr", False))
    # Immich can only delete an account: refused, never deleted instead.
    run(roster.ensure_account(pid, "immich", "Correct-Horse-12"))
    assert not roster.can_disable("immich") and roster.can_disable("jellyfin") and roster.can_disable("openwebui")
    with pytest.raises(ServiceError):
        run(roster.set_account_enabled(pid, "immich", False))
    assert homelab.immich_users and db.accounts_of(pid)["immich"]["status"] == "active"
    # Its photos go to a folder named after the e-mail address, not the Immich user id.
    assert homelab.immich_users[0]["storageLabel"] == homelab.immich_users[0]["email"].lower()
    # A "disabled" left by an older HomeRoster (proxy-only) can still be cleared.
    db.set_account_status(pid, "immich", "disabled")
    assert run(roster.set_account_enabled(pid, "immich", True)) == "account enabled"
    assert db.accounts_of(pid)["immich"]["status"] == "active"
    # Removing the parent's access keeps the child's: Seerr still opens and signs in with Jellyfin.
    run(roster.revoke(pid, "jellyfin"))
    assert "10.8.0.4" in homelab.acl("seerr") and roster.has_account(pid, "seerr")
    # Open WebUI: a disabled account is a "pending" one, kept with its chats.
    run(roster.ensure_account(pid, "openwebui", "Correct-Horse-12"))
    run(roster.set_account_enabled(pid, "openwebui", False))
    assert [u["role"] for u in homelab.owui_users] == ["pending"]
    run(roster.set_account_enabled(pid, "openwebui", True))
    assert [u["role"] for u in homelab.owui_users] == ["user"]


def test_giving_access_without_a_password_creates_no_account(roster, homelab, run):
    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("zoe", "Zoé", "zoe@example.com")
    result = run(roster.grant(pid, "jellyfin"))
    assert result["ok"] and result["account"] == "none" and "jellyfin" in db.grants_of(pid)
    assert not homelab.jf_users or all(u["Name"] != "Zoé" for u in homelab.jf_users)
    # With the password, the account is created with the access (and Seerr, signing in through it, needs none).
    assert run(roster.grant(pid, "jellyfin", "Correct-Horse-12"))["account"] == "active"
    result = run(roster.grant(pid, "seerr"))
    assert result["ok"] and result["account"] == "active" and "seerr" in db.accounts_of(pid)


def test_reset_password_follows_parent(roster, homelab, run):
    pid = db.create_person("sam", "Sam", "sam@example.com")
    run(roster.ensure_account(pid, "seerr", "Correct-Horse-12"))
    results = run(roster.reset_password(pid, ["jellyfin", "seerr", "immich"], "Another-Pass-34"))
    assert [(r["app"], r["ok"]) for r in results] == [("jellyfin", True), ("seerr", True), ("immich", False)]


def test_link_existing_accounts(roster, homelab, run):
    homelab.jf_users.append({"Id": "jf-sam", "Name": "Sam", "Policy": {}})
    homelab.seerr_users.append({"id": 7, "jf": "jf-sam"})
    homelab.owui_users.append({"id": "ow-sam", "email": "sam@example.com"})
    pid = db.create_person("sam", "Sam", "sam@example.com")
    assert run(roster.link_existing(pid)) == ["Jellyfin", "Seerr", "Open WebUI"]
    assert db.accounts_of(pid)["seerr"]["external_id"] == "7"


def test_delete_person_removes_everything(roster, homelab, run):
    roster.import_toml('admins = ["alex"]\n[users]\nsam = ["jellyfin"]\n')
    sam = db.person_by_slug("sam")
    run(roster.ensure_account(sam["id"], "seerr", "Correct-Horse-12"))
    results = run(roster.delete_person(sam["id"], delete_accounts=True))
    assert all(r["ok"] for r in results), results
    assert not any(p["name"].startswith("sam -") for p in homelab.peers)
    assert [u["Name"] for u in homelab.jf_users] == ["Alex"] and homelab.seerr_users == []
    assert db.person_by_slug("sam") is None


def test_deleted_immich_account_is_gone_for_good(roster, homelab, run):
    """Immich's trash keeps the e-mail taken: HomeRoster must delete with force, so the person can come back."""
    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("sam", "Sam", "sam@example.com")
    run(roster.ensure_account(pid, "immich", "Correct-Horse-12"))
    results = run(roster.delete_person(pid, delete_accounts=True))
    assert all(r["ok"] for r in results), results
    assert homelab.immich_users == [] and homelab.immich_trash == []
    pid = db.create_person("sam", "Sam", "sam@example.com")
    run(roster.ensure_account(pid, "immich", "Correct-Horse-12"))


def test_connectors_say_what_deleting_erases(roster, make_roster):
    assert roster.apps["immich"].data_kind == "photos" and roster.apps["immich"].data_critical
    assert roster.apps["jellyfin"].data_kind == "media" and not roster.apps["jellyfin"].data_critical
    nextcloud = {"connector": "rest", "url": "http://nc.test", "data_kind": "files",
                 "endpoints": {"create": {"method": "POST", "path": "/u"}, "delete": {"method": "DELETE", "path": "/u"}}}
    plain = {k: v for k, v in nextcloud.items() if k != "data_kind"}
    other = make_roster(apps={"nextcloud": nextcloud, "wiki": {**nextcloud, "data_kind": "nonsense"},
                              "files": {**plain, "logo": "nextcloud"}, "cloud": {**plain, "label": "Nextcloud"},
                              "notes": plain})
    assert other.apps["nextcloud"].data_critical and other.apps["wiki"].data_kind == "account"
    # Nextcloud is recognised without data_kind (an app saved from the Apps page has none)
    assert other.apps["files"].data_kind == other.apps["cloud"].data_kind == "files"
    assert other.apps["notes"].data_kind == "account"

def test_health_reports_every_service(roster, homelab, run):
    homelab.fail.add("immich.test")
    health = {h["label"]: h for h in run(roster.health_all())}
    assert health["WGDashboard"]["ok"] and health["WGDashboard"]["version"] == "v4.2.0"
    assert health["Nginx Proxy Manager"]["version"] == "2.12.3"
    assert not health["Immich"]["ok"] and "HTTP 404" in health["Immich"]["message"]
    assert health["E-mail (SMTP)"]["ok"]


def test_logos(make_roster, homelab, run, tmp_path):
    logo = tmp_path / "logo.png"
    logo.write_bytes(PNG)
    raw_apps = {"jellyfin": {"connector": "jellyfin", "url": "http://jellyfin.test", "api_key": "k", "logo": "builtin"}}
    roster = make_roster(homeroster={"owner": "Alex", "domain": "example.com", "logo": str(logo)}, apps=raw_apps)
    homelab_logo = run(roster.logo())
    assert homelab_logo.data == PNG and homelab_logo.cid == "homelab" and homelab_logo.url == ""  # a file: attached
    jellyfin = run(roster.logo("jellyfin"))
    assert jellyfin.data == (STATIC / "apps" / "jellyfin.png").read_bytes()   # no download
    assert jellyfin.src.endswith("/src/homeroster/static/apps/jellyfin.png")   # linked from the CDN
    assert not any("cdn" in c for c in homelab.calls)

    # Only the local file travels with the e-mail: inline, referenced by cid, without a file name.
    pid = db.create_person("ana", "Ana", "ana@example.com")
    db.set_grants(pid, {"jellyfin"})
    run(roster.send_welcome(pid))
    mail = homelab.mails[-1]
    images = [p for p in mail.walk() if p.get_content_maintype() == "image"]
    assert [p["Content-ID"] for p in images] == ["<homelab>"] and 'src="cid:homelab"' in mail.get_body(("html",)).get_content()
    assert images[0].get_content_disposition() == "inline" and images[0].get_filename() is None


def test_logo_keeps_its_proportions():
    wide = PNG[:16] + (1123).to_bytes(4, "big") + (512).to_bytes(4, "big") + PNG[24:]   # Nextcloud's icon
    assert logos.dimensions(wide) == (1123, 512) and logos.fit(wide, 44) == (44, 20)
    jpeg = b"\xff\xd8\xff\xe0\x00\x10" + bytes(14) + b"\xff\xc0\x00\x11\x08\x00\x40\x00\x80" + bytes(10)
    assert logos.fit(jpeg, 44) == (44, 22)
    assert logos.fit(b"not an image", 44) == (44, 44)


def test_tv_devices_only_open_jellyfin(roster, homelab, run):
    """A TV opens Jellyfin when its owner may, nothing else, whatever the owner's rights (admins included)."""
    homelab.peers += [
        {"id": "PK-alex-tv", "name": "alex - tv salon", "allowed_ip": "10.8.0.20/32", "status": "stopped"},
        {"id": "PK-sam-tv", "name": "sam - tv", "allowed_ip": "10.8.0.21/32", "status": "stopped"},
        {"id": "PK-kim-tv", "name": "kim - TV-bedroom", "allowed_ip": "10.8.0.22/32", "status": "stopped"},
    ]
    roster.import_toml('admins = ["alex"]\n[users]\nsam = ["jellyfin", "immich"]\nkim = ["immich"]\n')
    assert run(roster.sync_access(reason="test"))["ok"]
    assert set(homelab.acl("jellyfin")) == {"10.8.0.2", "10.8.0.3", "10.8.0.4", "10.8.0.20", "10.8.0.21", "all"}   # not kim's TV
    for site in ("immich", "seerr", "openwebui", "radarr", "roster"):           # no TV anywhere else, not even the admin's
        assert not {"10.8.0.20", "10.8.0.21", "10.8.0.22"} & set(homelab.acl(site)), site
    assert "10.8.0.4" in homelab.acl("immich")                           # sam's laptop keeps sam's rights


def test_an_admin_tv_is_not_an_admin_device(roster, homelab, run):
    homelab.peers = [{"id": "PK-alex-tv", "name": "alex - tv", "allowed_ip": "10.8.0.20/32", "status": "stopped"}]
    roster.import_toml('admins = ["alex"]\n')
    report = run(roster.sync_access(reason="test"))
    assert not report["ok"] and "admin" in report["error"] and homelab.acls == []


def test_tv_names():
    assert all(is_tv(n) for n in ("tv", "TV", "tv salon", "tv-bedroom", "tv_2"))
    assert not any(is_tv(n) for n in ("tablet", "tvbox", "phone", "laptop", ""))


def test_new_app_email_lists_the_new_app_first(roster, homelab, run):
    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("sam", "Sam", "sam@example.com")
    assert run(roster.grant(pid, "jellyfin", "Correct-Horse-12"))["ok"]
    assert not roster.has_account(pid, "openwebui")                    # no account yet: nothing to announce
    assert run(roster.grant(pid, "openwebui", "Correct-Horse-12"))["ok"] and roster.has_account(pid, "openwebui")
    run(roster.send_welcome(pid, new_app="openwebui"))
    mail = homelab.mails[-1]
    html = mail.get_body(("html",)).get_content()
    assert mail["Subject"] == "New app: Open WebUI"
    assert html.index("Open WebUI") < html.index("Jellyfin") and "Your other apps" in html
    assert "Sam, a new app is waiting for you" in html and "Install" not in html   # no VPN set-up steps: they have it
    assert 'vertical-align:3px;">\U0001F389</span>' in html                         # emoji raised by the template
    text = mail.get_body(("plain",)).get_content()
    assert text.index("YOUR NEW APP") < text.index("- Open WebUI") < text.index("YOUR OTHER APPS") < text.index("- Jellyfin")


def test_apps_are_listed_in_a_sensible_order(make_roster):
    rest = {"connector": "rest", "url": "http://nc.test",
            "endpoints": {"create": {"method": "POST", "path": "/u"}, "delete": {"method": "DELETE", "path": "/u"}}}
    apps = {"ha": {"connector": "homeassistant", "url": "http://ha.test", "token": "t"},
            "openwebui": {"connector": "openwebui", "url": "http://ai.test", "api_key": "k"},
            "nextcloud": {**rest, "logo": "nextcloud"},
            "seerr": {"connector": "seerr", "url": "http://seerr.test", "api_key": "k"},
            "immich": {"connector": "immich", "url": "http://immich.test", "api_key": "k"},
            "jellyfin": {"connector": "jellyfin", "url": "http://jellyfin.test", "api_key": "k"}}
    roster = make_roster(apps=apps)
    assert list(roster.apps) == ["jellyfin", "seerr", "immich", "nextcloud", "openwebui", "ha"]


def test_logins_are_first_last_and_apps_show_the_first_name(roster, homelab, run):
    taken = {"julia_martin"}
    assert person_slug("Julia", "Martin", lambda s: False) == "julia_martin"          # the first one: no number
    assert person_slug("Julia", "Martin", taken.__contains__) == "julia_martin_2"
    taken.add("julia_martin_2")
    assert person_slug("Julia", "Martin", taken.__contains__) == "julia_martin_3"
    long = slugify("A" * 30 + " " + "B" * 30)
    assert len(long) == 32 and person_slug("A" * 30, "B" * 30, {long}.__contains__) == long[:30] + "_2"   # 32 chars max

    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("julia_martin_2", "Julia", "julia@example.com", last_name="Martin")
    person = roster.person(pid)
    assert person.login_name == "Julia Martin 2" and person.full_name == "Julia Martin"
    assert "julia" not in person.login_candidates                     # another Julia's account is never linked
    run(roster.grant(pid, "seerr", "Correct-Horse-12"))
    assert homelab.jf_users[-1]["Name"] == "Julia Martin 2"           # Jellyfin: its login is what it shows
    assert db.accounts_of(pid)["jellyfin"]["login"] == "Julia Martin 2"
    assert homelab.seerr_settings[str(db.accounts_of(pid)["seerr"]["external_id"])]["username"] == "Julia"
    run(roster.grant(pid, "openwebui", "Correct-Horse-12"))
    assert homelab.owui_users[-1]["name"] == "Julia"                  # the first name only
    legacy = roster.person(db.create_person("sam", "Sam"))
    assert legacy.login_name == "Sam" and "sam" in legacy.login_candidates


def test_an_existing_database_gets_the_last_name_column(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE people (id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL UNIQUE, "
                "display_name TEXT NOT NULL, email TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT 'en', "
                "is_admin INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
    old.execute("INSERT INTO people(slug, display_name, created_at, updated_at) VALUES('julia', 'Julia', 0, 0)")
    old.commit()
    old.close()
    db.connect(str(path))
    assert db.person_by_slug("julia")["last_name"] == ""


def test_welcome_email_attaches_the_vpn_files(roster, homelab, run):
    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("riley", "Riley", "riley@example.com", "fr")
    db.set_grants(pid, {"jellyfin", "seerr"})
    db.job_create("j1", "creation", pid, roster.plan_steps({"jellyfin", "seerr"}, True))
    run(roster.run_creation("j1", pid, "Tiger-Lamp-42-Orchard", {"jellyfin", "seerr"}, roster.default_devices, True))
    assert db.job_get("j1")["status"] == "done"
    assert db.job_get("j1")["result"]["device_name"] == "riley - phone"             # the QR code of the job page
    mail = homelab.mails[-1]
    files = {f.get_filename(): f.get_content() for f in mail.iter_attachments()}
    assert set(files) == {"vpn_phone.conf", "vpn_laptop.conf"} and len(set(files.values())) == 2   # one key each
    assert all(f.startswith(b"[Interface]") for f in files.values())
    html, text = (mail.get_body((kind,)).get_content() for kind in ("html", "plain"))
    for body in (html, text):
        assert "vpn_phone.conf" in body and "vpn_laptop.conf" in body and "PrivateKey" not in body
        assert all(url in body for *_, url in roster.vpn.client_links) and "Tiger" not in body
        assert "Demande ton mot de passe à Alex" in body and "Plateforme de streaming" in body
    run(roster.send_welcome(pid, new_app="jellyfin"))
    assert not list(homelab.mails[-1].iter_attachments())                             # only the welcome e-mail


def test_welcome_email_is_sent_without_an_unreadable_vpn_file(roster, homelab, run, monkeypatch):
    pid = _sam_with_jellyfin_and_seerr(roster, run)

    async def missing(device_id):
        raise ServiceError("WireGuard", "errors.config_missing")

    monkeypatch.setattr(roster.vpn, "client_config", missing)
    assert "not attached: laptop" in run(roster.send_welcome(pid))
    mail = homelab.mails[-1]
    html = mail.get_body(("html",)).get_content()
    assert not list(mail.iter_attachments()) and "vpn_laptop.conf" not in html and "QR code" in html
    homelab.fail.add("wg.test")                                                      # the whole VPN is down
    assert "not attached" in run(roster.send_welcome(pid)) and len(homelab.mails) == 2


def test_vpn_file_names_fit_wireguard_and_stay_unique(roster, homelab, run):
    homelab.peers += [{"id": f"PK-{n}", "name": f"sam - {n}", "allowed_ip": f"10.8.0.{40 + i}/32", "status": "stopped"}
                      for i, n in enumerate(("tablette_salon_1", "tablette_salon_2", "tv"))]
    roster.import_toml('admins = ["alex"]\n[users]\nsam = []\n')
    files = run(roster.vpn_files(db.person_by_slug("sam")["id"]))
    names = [f["file"].removesuffix(".conf") for f in files]
    assert len(set(names)) == 4 and all(len(n) <= 15 for n in names)
    assert [f["kind"] for f in files] == ["laptop", "other", "other", "tv"]


def test_one_failing_device_does_not_prevent_the_other(roster, homelab, run, monkeypatch):
    roster.import_toml('admins = ["alex"]\n')
    pid = db.create_person("riley", "Riley")
    create = roster.vpn.create_device

    async def flaky(name, owner):
        if name.endswith("phone"):
            raise ServiceError("WireGuard", "errors.timeout")
        return await create(name, owner)

    monkeypatch.setattr(roster.vpn, "create_device", flaky)
    db.job_create("j1", "creation", pid, roster.plan_steps(set(), False))
    run(roster.run_creation("j1", pid, "", set(), ["phone", "laptop"], False))
    job = db.job_get("j1")
    assert job["status"] == "partial" and "phone:" in job["steps"][0]["message"]
    assert job["result"]["device_name"] == "riley - laptop"


def test_default_devices(make_roster):
    def devices(**core):
        return Config.from_dict({**CONFIG, "homeroster": {"owner": "Alex", **core}}).default_devices

    assert devices() == devices(default_device="phone") == ["phone", "laptop"]      # an older configuration too
    assert devices(default_device="mobile") == ["mobile"]
    assert devices(default_devices=["phone", "TV salon", "phone"]) == ["phone", "tv_salon"]
    vpn = {"provider": "headscale", "url": "http://headscale.test", "api_key": "k"}
    assert make_roster(vpn=vpn).default_devices == ["phone"]                          # one invitation is enough


def test_welcome_email_says_how_to_get_a_tv_file(roster, homelab, run):
    pid = _sam_with_jellyfin_and_seerr(roster, run)

    def body() -> str:
        run(roster.send_welcome(pid))
        return homelab.mails[-1].get_body(("html",)).get_content()

    assert "to use Jellyfin on your TV, ask Alex" in body()
    run(roster.add_device(pid, "tv"))
    assert "on your TV, ask" not in body()                                            # they have the file
    run(roster.delete_device(pid, next(f["id"] for f in run(roster.vpn_files(pid)) if f["kind"] == "tv")))
    db.set_grants(pid, {"immich"})
    assert "on your TV, ask" not in body()                                            # a TV would open nothing


def test_emails_come_from_the_owner_s_server(make_roster, homelab, run):
    def sender(slug: str, language: str, **options) -> str:
        roster = make_roster(mail={**CONFIG["mail"], **options})
        roster.config.owner = "Alex"
        run(roster.send_welcome(db.create_person(slug, "Sam", "sam@example.com", language)))
        return homelab.mails[-1]["From"].addresses[0].display_name

    assert sender("a", "fr") == sender("b", "fr", from_name=CONFIG["homeroster"]["owner"]) == "Serveur de Alex"
    assert sender("c", "en") == "Alex's server"                                       # the person's language
    assert sender("d", "fr", from_name="The Smiths") == "The Smiths"                  # chosen by the admin: kept


def test_gmail_does_not_group_the_same_email_sent_twice(roster, homelab, run):
    pid = db.create_person("sam", "Sam", "sam@example.com")
    for _ in range(2):
        run(roster.send_welcome(pid))
    first, second = homelab.mails
    assert first["Subject"] == second["Subject"]
    for header in ("Message-ID", "References", "X-Entity-Ref-ID"):
        assert first[header] and second[header] and first[header] != second[header], header
    assert second["References"] != first["Message-ID"]
