"""Streamystats: Jellyfin sign-in, and a clean database when HomeRoster deletes the Jellyfin account."""

from __future__ import annotations

import copy

import pytest

from homeroster import db
from homeroster.providers.apps.streamystats import Streamystats, jellyfin_id

from fakes import CONFIG, FakeStreamystatsDb

STREAMYSTATS = {"connector": "streamystats", "url": "http://streamystats.test", "db_host": "192.168.1.207",
                "db_password": "ss-db-pass"}


@pytest.fixture()
def ss_db(monkeypatch, homelab):
    fake = FakeStreamystatsDb(homelab)
    monkeypatch.setattr(Streamystats, "connect", staticmethod(fake.connect))
    return fake


@pytest.fixture()
def roster(make_roster):
    apps = copy.deepcopy(CONFIG["apps"])
    apps["streamystats"] = copy.deepcopy(STREAMYSTATS)
    roster = make_roster(apps=apps)
    roster.import_toml('admins = ["alex"]\n')
    return roster


def _clean(ss_db: FakeStreamystatsDb, user_id: str) -> bool:
    return (user_id not in ss_db.users and user_id not in ss_db.excluded
            and all(user_id not in rows for rows in ss_db.rows.values()))


def test_health(roster, ss_db, run):
    health = run(roster.app("streamystats").health())
    assert health.ok and health.version == "2.22.3"


def test_signs_in_with_jellyfin_and_is_cleaned_on_deletion(roster, homelab, ss_db, run):
    app = roster.app("streamystats")
    assert app.parent == "jellyfin" and not app.manages_password
    pid = db.create_person("julia", "Julia", "julia@example.com")
    account = run(roster.ensure_account(pid, "streamystats", "Correct-Horse-12"))     # Jellyfin account first
    jf = db.accounts_of(pid)["jellyfin"]
    assert account.external_id == jellyfin_id(jf["external_id"]) and account.login == jf["login"]
    ss_db.add_user(account.external_id)                                              # the sync copies her
    ss_db.add_user("someone-else")
    assert run(app.find(roster.person(pid), roster._account(jf))) == account         # linked again if needed

    results = run(roster.delete_person(pid, delete_accounts=True))
    assert all(r["ok"] for r in results), results
    assert _clean(ss_db, account.external_id) and "someone-else" in ss_db.users       # only her data
    assert ss_db.jellyfin_had_user_when_deleted == [False]                            # after Jellyfin: no re-sync
    labels = [r["label"] for r in results]
    assert labels.index("Jellyfin") < labels.index("Streamystats")


def test_history_is_cleaned_even_without_the_app(roster, homelab, ss_db, run):
    """Streamystats records every Jellyfin user: deleting the Jellyfin account cleans it, granted or not."""
    pid = db.create_person("sam", "Sam", "sam@example.com")
    jf = run(roster.ensure_account(pid, "jellyfin", "Correct-Horse-12"))
    ss_db.add_user(jellyfin_id(jf.external_id))
    results = run(roster.delete_person(pid, delete_accounts=True))
    assert {"label": "Streamystats", "ok": True, "message": "account deleted"} in results
    assert _clean(ss_db, jellyfin_id(jf.external_id))


def test_a_refused_cleanup_changes_nothing(roster, homelab, ss_db, run):
    pid = db.create_person("sam", "Sam", "sam@example.com")
    account = run(roster.ensure_account(pid, "streamystats", "Correct-Horse-12"))
    ss_db.add_user(account.external_id)
    ss_db.fail_on = "hidden_recommendations"
    results = run(roster.delete_person(pid, delete_accounts=True))
    failed = next(r for r in results if r["label"] == "Streamystats")
    assert not failed["ok"] and "permission denied for table hidden_recommendations" in failed["message"]
    assert account.external_id in ss_db.users and account.external_id in ss_db.rows["sessions"]  # rolled back
    assert ss_db.log[-2:] == ["ROLLBACK", "close"]
