"""Deleting a person erases their data for good: an app's "OK" is checked, a failure is remembered and retried."""

from __future__ import annotations

import copy

import pytest

from homeroster import db
from homeroster.core import roster as core
from homeroster.providers.apps import immich
from homeroster.providers.base import ERASE_TIMEOUT, HttpService
from test_streamystats import STREAMYSTATS
from test_web import _client, _csrf, _setup

from fakes import CONFIG, NEXTCLOUD, FakeStreamystatsDb

PASSWORD = "Correct-Horse-12"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(immich, "ERASE_WAIT", 0.0)
    monkeypatch.setattr(immich, "ERASE_POLL", 0.0)


@pytest.fixture()
def roster(make_roster):
    roster = make_roster(apps={**copy.deepcopy(CONFIG["apps"]), "nextcloud": copy.deepcopy(NEXTCLOUD)})
    roster.import_toml('admins = ["alex"]\n')
    return roster


def _julia(roster, run, *apps: str) -> int:
    pid = db.create_person("julia", "Julia", "julia@example.com")
    for app in apps:
        run(roster.ensure_account(pid, app, PASSWORD))
    return pid


def _result(results, label):
    return next(r for r in results if r["label"] == label)


def _stalled(homelab):
    homelab.immich_trash[0]["deletedAt"] = "2026-01-01T00:00:00.000Z"


def test_immich_saying_ok_is_not_enough(roster, homelab, run):
    """Immich accepts the deletion, then its job fails on an open file: the user stays "removing", files on disk."""
    pid = _julia(roster, run, "immich")
    homelab.immich_file_open = True
    result = _result(run(roster.delete_person(pid, delete_accounts=True)), "Immich")
    assert not result["ok"] and "restart Immich" in result["message"]
    assert db.person_by_id(pid) is None and [e["app"] for e in db.erasures()] == ["immich"]
    assert run(roster.retry_erasures()) == 1 and db.erasures()[0]["attempts"] == 1      # not due yet

    assert run(roster.retry_erasures(force=True)) == 1                                  # asked just now: only watched
    assert homelab.immich_users == [] and homelab.immich_trash[0]["status"] == "removing"

    _stalled(homelab)
    homelab.immich_file_open = False                                                    # Immich restarted
    assert run(roster.retry_erasures(force=True)) == 0
    assert homelab.immich_users == [] and homelab.immich_trash == []
    audit = db.one("SELECT * FROM audit WHERE action = 'data_erased'")
    assert audit["target"] == "julia" and audit["ok"]


def test_immich_user_already_in_the_trash_is_erased(roster, homelab, run):
    pid = _julia(roster, run, "immich")
    user = homelab.immich_users.pop()
    homelab.immich_trash.append({**user, "status": "deleted", "deletedAt": "2026-12-22T19:45:05.000Z"})
    assert _result(run(roster.delete_person(pid, delete_accounts=True)), "Immich")["ok"]
    assert homelab.immich_users == homelab.immich_trash == []


def test_the_admin_is_told_once_when_it_lasts(roster, homelab, run):
    pid = _julia(roster, run, "immich")
    homelab.immich_file_open = True
    run(roster.delete_person(pid, delete_accounts=True))
    for _ in range(core.ERASE_ALERT_AFTER + 2):
        run(roster.retry_erasures(force=True))
    assert len(homelab.mails) == 1 and "Julia" in homelab.mails[0]["Subject"]
    row = db.erasures()[0]
    assert row["next_try"] - core.time.time() <= core.ERASE_RETRY_MAX


def test_an_unreachable_app_is_retried(roster, homelab, run):
    pid = _julia(roster, run, "nextcloud", "openwebui")
    homelab.down.add("nextcloud.test")
    results = run(roster.delete_person(pid, delete_accounts=True))
    assert not _result(results, "Nextcloud")["ok"] and _result(results, "Open WebUI")["ok"]
    assert "julia" in homelab.nc_users and [e["app"] for e in db.erasures()] == ["nextcloud"]
    homelab.down.clear()
    assert run(roster.retry_erasures(force=True)) == 0 and "julia" not in homelab.nc_users


def test_nextcloud_is_given_time_and_checked(roster, homelab, run, monkeypatch):
    limits = []
    request = HttpService.request

    async def spy(self, method, path, **kwargs):
        if method == "DELETE" and "/cloud/users/" in path:
            limits.append(kwargs["time_limit"])
        return await request(self, method, path, **kwargs)

    monkeypatch.setattr(HttpService, "request", spy)
    homelab.nc_users["admin"] = {"email": ""}
    pid = _julia(roster, run, "nextcloud")
    homelab.nc_delete_ignored = True
    result = _result(run(roster.delete_person(pid, delete_accounts=True)), "Nextcloud")
    assert not result["ok"] and "still lists" in result["message"]
    del homelab.nc_users["julia"]                                       # finished late: nothing left to ask for
    assert run(roster.retry_erasures(force=True)) == 0
    assert limits == [ERASE_TIMEOUT]


def test_an_account_given_again_is_never_erased(roster, homelab, run):
    """The Nextcloud id is the login: a pending erasure must not delete the account of a person created since."""
    pid = _julia(roster, run, "nextcloud")
    homelab.down.add("nextcloud.test")
    run(roster.delete_person(pid, delete_accounts=True))
    homelab.down.clear()
    del homelab.nc_users["julia"]
    _julia(roster, run, "nextcloud")
    assert db.erasures() == [] and run(roster.retry_erasures(force=True)) == 0
    assert "julia" in homelab.nc_users


def test_an_interrupted_deletion_is_resumed(roster, homelab, run, monkeypatch):
    """HomeRoster stops right after forgetting the person: the accounts are still erased at the next start."""
    pid = _julia(roster, run, "immich", "nextcloud")

    async def stopped(**kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(roster, "sync_access", stopped)
    with pytest.raises(KeyboardInterrupt):
        run(roster.delete_person(pid, delete_accounts=True))
    assert db.person_by_id(pid) is None and len(db.erasures()) == 2
    assert run(roster.retry_erasures(force=True)) == 0
    assert homelab.immich_users == [] and "julia" not in homelab.nc_users


def test_keeping_the_accounts_erases_nothing(roster, homelab, run):
    pid = _julia(roster, run, "immich", "nextcloud")
    run(roster.delete_person(pid, delete_accounts=False))
    assert db.erasures() == [] and homelab.immich_users and "julia" in homelab.nc_users


def test_streamystats_waits_for_jellyfin(make_roster, homelab, run, monkeypatch):
    """Cleaned while the Jellyfin user still exists, Streamystats would bring them back."""
    fake = FakeStreamystatsDb(homelab)
    roster = make_roster(apps={**copy.deepcopy(CONFIG["apps"]), "streamystats": copy.deepcopy(STREAMYSTATS)})
    monkeypatch.setattr(type(roster.app("streamystats")), "connect", staticmethod(fake.connect))
    roster.import_toml('admins = ["alex"]\n')
    pid = _julia(roster, run, "jellyfin")
    user_id = db.accounts_of(pid)["jellyfin"]["external_id"].replace("-", "").lower()
    fake.add_user(user_id)
    homelab.down.add("jellyfin.test")
    results = run(roster.delete_person(pid, delete_accounts=True))
    assert "waiting for the Jellyfin account" in _result(results, "Streamystats")["message"] and user_id in fake.users
    homelab.down.clear()
    assert run(roster.retry_erasures(force=True)) == 0
    assert user_id not in fake.users and fake.jellyfin_had_user_when_deleted == [False]


def test_status_page_lists_and_retries_pending_erasures(roster, homelab, run):
    pid = _julia(roster, run, "immich")
    homelab.immich_file_open = True
    run(roster.delete_person(pid, delete_accounts=True))
    _stalled(homelab)
    with _client(roster) as client:
        _setup(client)
        text = client.get("/status").text
        assert "Data being erased" in text and "Julia · Immich" in text
        client.post("/status/erase", data={"csrf": "forged"}, follow_redirects=False)
        assert len(db.erasures()) == 1 and homelab.immich_trash
        homelab.immich_file_open = False
        client.post("/status/erase", data={"csrf": _csrf(text)}, follow_redirects=False)
        assert db.erasures() == [] and homelab.immich_trash == []
        assert "Data being erased" not in client.get("/status").text
