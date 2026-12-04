"""Accounts to link (accounts created in the apps, outside HomeRoster) and the Status page that opens at once."""

from __future__ import annotations

from homeroster import db
from test_web import _client, _csrf, _setup


def test_accounts_created_outside_homeroster_are_listed_and_linked(roster, homelab, run):
    homelab.jf_users.append({"Id": "jf-bob", "Name": "Bob", "Policy": {"IsAdministrator": False, "IsDisabled": False}})
    homelab.immich_users.append({"id": "im-bob", "email": "bob@example.com"})
    with _client(roster) as client:
        _setup(client)
        csrf = _csrf(client.get("/settings").text)
        client.post("/settings/import", data={"csrf": csrf, "toml": 'admins = ["alex"]\n[users]\n'})
        assert db.accounts_of(db.person_by_slug("alex")["id"])["jellyfin"]["external_id"] == "jf-admin"   # found by name

        assert client.get("/accounts").status_code == 200                       # opens without asking the apps
        listing = client.get("/accounts/list").text
        assert 'value="jf-bob"' in listing and 'value="im-bob"' in listing
        assert 'value="jf-admin"' not in listing                                # Alex's account is managed already

        # Bob's Jellyfin account becomes a new person, granted Jellyfin.
        r = client.post("/accounts/adopt", data={"csrf": csrf, "app_id": "jellyfin", "external_id": "jf-bob",
                                                  "person": "new", "name": "Bob"})
        assert r.status_code == 200 and "managed by HomeRoster" in r.text
        bob = db.person_by_slug("bob")
        assert db.accounts_of(bob["id"])["jellyfin"]["external_id"] == "jf-bob" and "jellyfin" in db.grants_of(bob["id"])

        # His Immich account goes to the same, existing person.
        client.post("/accounts/adopt", data={"csrf": csrf, "app_id": "immich", "external_id": "im-bob", "person": str(bob["id"])})
        assert db.accounts_of(bob["id"])["immich"]["external_id"] == "im-bob"
        listing = client.get("/accounts/list").text
        assert 'value="jf-bob"' not in listing and 'value="im-bob"' not in listing

        # A person keeps one account per app, and an account that left the app cannot be linked.
        homelab.jf_users.append({"Id": "jf-bob2", "Name": "Bobby", "Policy": {"IsAdministrator": False, "IsDisabled": False}})
        r = client.post("/accounts/adopt", data={"csrf": csrf, "app_id": "jellyfin", "external_id": "jf-bob2", "person": str(bob["id"])})
        assert "already has an account" in r.text
        r = client.post("/accounts/adopt", data={"csrf": csrf, "app_id": "jellyfin", "external_id": "jf-gone",
                                                  "person": "new", "name": "Ghost"})
        assert "no longer exists" in r.text and db.person_by_slug("ghost") is None   # nobody created for nothing


def test_status_page_opens_without_waiting_for_the_services(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        before = len(homelab.calls)
        page = client.get("/status")
        assert page.status_code == 200 and 'data-load="/status/health"' in page.text
        assert len(homelab.calls) == before                                     # no service was asked

        cards = client.get("/status/health").text
        assert 'href="/apps#app-jellyfin"' in cards and 'href="/services#vpn"' in cards and 'href="/services#mail"' in cards
        asked = len(homelab.calls)
        assert 'href="/apps#app-jellyfin"' in client.get("/status").text         # a recent test is shown at once
        assert len(homelab.calls) == asked

        homelab.fail.add("jellyfin.test")
        assert "simulated outage" in client.get("/status/health?fresh=1").text  # the Test button asks again
