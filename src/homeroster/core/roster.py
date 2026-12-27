"""The heart of HomeRoster: create, update and remove a person across the whole homelab.

Rules that matter:
- Access rights (reverse proxy allow-lists) are rebuilt from HomeRoster's database: it is the source of truth.
- A sync is NEVER applied when no admin device is found, so the admin can never lock themselves out.
- Every step is independent: if one app fails, the VPN, the other apps and the e-mail are still done.
- User passwords are never logged, and only stored encrypted (``vault.py``), for the person page.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import sqlite3
import time
import tomllib
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import segno

from .. import db, logos, vault
from ..config import Config
from ..i18n import localized, t
from ..naming import SLUG_RE, device_name, is_tv, parse_device_name
from ..providers.apps.base import Account, AppConnector, Person
from ..providers.base import Health, ServiceError, error_message
from ..providers.mail.base import Attachment, InlineImage, Mailer
from ..providers.proxy.base import AccessPolicy, AccessProxy
from ..providers.registry import (
    APP_CONNECTORS,
    MAIL_PROVIDERS,
    PROXY_PROVIDERS,
    VPN_PROVIDERS,
    load_plugins,
    lookup,
)
from ..providers.vpn.base import Device, VpnProvider
from ..templating import render

log = logging.getLogger("homeroster")

SYNC_ALERT_AFTER = 3  # consecutive failed syncs before e-mailing the admin
ERASE_FIRST_RETRY = 900.0  # an erasure interrupted by a restart is resumed after this
ERASE_RETRY_MAX = 6 * 3600.0  # failed erasures are retried after 1, 2, 4... minutes, then at this pace, until done
ERASE_ALERT_AFTER = 5  # failed attempts (about 15 minutes) before e-mailing the admin
INVITATION_TTL = 7 * 24 * 3600  # an unused VPN invitation is forgotten after a week
PROBE_TIMEOUT = 6.0  # a service that does not answer within this is reported as such (Status, Accounts pages)
HEALTH_MAX_AGE = 60.0  # the Status page reuses a health report this recent (its Test button forces a new one)


#: The order apps are listed in, everywhere (pages and e-mails), by what they hold: films first, then photos,
#: files, passwords, AI chats, and the rest. An app using another one comes right after it (Seerr after Jellyfin).
DISPLAY_ORDER = ("media", "photos", "files", "vault", "chats", "requests", "account")


def _order_by_dependency(apps: dict[str, AppConnector]) -> dict[str, AppConnector]:
    """Each app followed by the apps signing in through it, families sorted by ``DISPLAY_ORDER``, then by
    configuration order. A parent always comes before its children, so its account is created first."""
    for app in apps.values():
        if app.parent and app.parent not in apps:
            raise ValueError(f"app '{app.id}' uses '{app.parent}', which is not configured")
        if app.parent == app.id:
            raise ValueError(f"app '{app.id}' cannot use itself")

    def depth(app: AppConnector, seen: tuple[str, ...] = ()) -> int:
        if not app.parent:
            return 0
        if app.id in seen:
            raise ValueError(f"circular 'uses' between apps: {' -> '.join((*seen, app.id))}")
        return 1 + depth(apps[app.parent], (*seen, app.id))

    for app in apps.values():
        depth(app)  # rejects circular "uses"
    position = {app_id: i for i, app_id in enumerate(apps)}
    rank = {kind: i for i, kind in enumerate(DISPLAY_ORDER)}

    def key(app: AppConnector) -> tuple[int, int]:
        return rank.get(app.data_kind, len(rank)), position[app.id]

    ordered: dict[str, AppConnector] = {}

    def add(app: AppConnector) -> None:
        ordered[app.id] = app
        for child in sorted((a for a in apps.values() if a.parent == app.id), key=key):
            add(child)

    for root in sorted((a for a in apps.values() if not a.parent), key=key):
        add(root)
    return ordered


#: Erasures being run right now. Shared by every Roster: the Services page may replace it mid-run.
_erasing: set[int] = set()


def _mail_options(config: Config) -> dict[str, Any]:
    """The mail options. A sender's name that is only the owner's ("Alex") is dropped: ``Roster.sender`` is clearer."""
    options = dict(config.mail.options) if config.mail else {}
    if str(options.get("from_name") or "").strip().casefold() == config.owner.strip().casefold():
        options["from_name"] = ""
    return options


class Roster:
    def __init__(self, config: Config):
        load_plugins(config.plugins)
        self.config = config
        self.vpn: VpnProvider = lookup(VPN_PROVIDERS, "VPN provider", config.vpn.provider)(config.vpn.options)
        self.proxy: AccessProxy = lookup(PROXY_PROVIDERS, "proxy provider", config.proxy.provider)(config.proxy.options)
        self.mail: Mailer | None = (
            lookup(MAIL_PROVIDERS, "mail provider", config.mail.provider)(_mail_options(config)) if config.mail else None)
        apps = {app_id: lookup(APP_CONNECTORS, "app connector", options["connector"])(app_id, options, domain=config.domain)
                for app_id, options in config.apps.items()}
        self.apps: dict[str, AppConnector] = _order_by_dependency(apps)
        self._hosts = {app.hostname: app.id for app in self.apps.values()}
        self.proxy.managed_sites = list(self.apps)
        self._sync_lock = asyncio.Lock()
        self._health: tuple[float, list[dict[str, Any]]] | None = None
        self._devices: tuple[float, list[Device]] | None = None

    # ================================================================== helpers

    def sender(self, lang: str | None = None) -> str:
        """The sender's name of the e-mails when ``mail.from_name`` gives none: "Alex's server", in ``lang``."""
        return t("email.server_of", lang, owner=self.config.owner)

    def person(self, pid: int) -> Person:
        row = db.person_by_id(pid)
        if row is None:
            raise ServiceError("HomeRoster", "errors.person_missing")
        return self._person(row)

    @staticmethod
    def _person(row: sqlite3.Row) -> Person:
        return Person(id=row["id"], slug=row["slug"], name=row["display_name"], email=row["email"],
                      language=row["language"], last_name=row["last_name"])

    def app(self, app_id: str) -> AppConnector:
        try:
            return self.apps[app_id]
        except KeyError:
            raise ServiceError(app_id, "errors.unknown_app") from None

    def children_of(self, app_id: str) -> list[str]:
        return [a.id for a in self.apps.values() if a.parent == app_id]

    def site_for_host(self, hostname: str) -> str:
        hostname = hostname.lower()
        return self._hosts.get(hostname) or hostname.split(".")[0]

    @staticmethod
    def _account(row: sqlite3.Row | None) -> Account | None:
        return Account(row["external_id"], row["login"]) if row else None

    # ================================================================== devices and access rights

    # ---- invitations (invitation VPNs: Tailscale, Headscale, NetBird, ZeroTier)

    @staticmethod
    def _invitations() -> dict[str, dict[str, Any]]:
        """Pending invitations, ``{id: {name, slug, invite, created}}``, kept until used, revoked or expired."""
        now = time.time()
        invites = db.kv_get("vpn_invitations", {}) or {}
        return {k: v for k, v in invites.items() if now - float(v.get("created", 0)) < INVITATION_TTL}

    @staticmethod
    def _save_invitations(invites: dict[str, dict[str, Any]]) -> None:
        db.kv_set("vpn_invitations", invites)

    def _remember(self, device: Device, slug: str) -> None:
        invites = self._invitations()
        invites[device.id] = {"name": device.name, "slug": slug, "invite": str(device.extra.get("invite", "")),
                              "created": time.time()}
        self._save_invitations(invites)

    async def _vpn_devices(self, max_age: float) -> list[Device]:
        """The VPN's devices, reused for ``max_age`` seconds (pages); a change made here forgets them."""
        if self._devices and time.time() - self._devices[0] < max_age:
            return self._devices[1]
        devices = await self.vpn.devices()
        self._devices = (time.time(), devices)
        return devices

    async def devices_by_person(self, *, max_age: float = 0) -> tuple[dict[str, list[Device]], list[Device]]:
        """``{slug: [devices]}`` (pending invitations included) plus the devices nobody owns.

        ``max_age``: a VPN listing this recent may be reused (the pages pass a few seconds; a sync never does)."""
        devices = await self._vpn_devices(max_age)
        invites = self._invitations()
        if invites:
            pending = [Device(id=k, name=v["name"], ip="", owner=v["slug"], pending=True,
                              extra={"created": v["created"]}) for k, v in invites.items()]
            for invite_id in await self.vpn.claim(pending):
                invites.pop(invite_id, None)
            devices = await self._vpn_devices(0) if len(invites) != len(pending) else devices
        emails = {p["email"].lower(): p["slug"] for p in db.people() if p["email"]}
        by_person: dict[str, list[Device]] = {}
        unmatched: list[Device] = []
        for device in devices:
            owner = emails.get(device.owner.lower(), device.owner) if device.owner else ""
            parsed = parse_device_name(device.name)
            device.extra["tv"] = is_tv(parsed[1] if parsed else device.name)
            if owner:
                device.extra["device"] = parsed[1] if parsed and parsed[0] == owner else device.name
                by_person.setdefault(owner, []).append(device)
            elif parsed:
                device.extra["device"] = parsed[1]
                by_person.setdefault(parsed[0], []).append(device)
            else:
                unmatched.append(device)
        # An invitation is used once a device of that person shows up after it was sent.
        for invite_id, invite in list(invites.items()):
            used = any(float(d.extra.get("created") or 0) >= invite["created"] for d in by_person.get(invite["slug"], []))
            if used:
                invites.pop(invite_id)
                continue
            by_person.setdefault(invite["slug"], []).append(Device(
                id=invite_id, name=invite["name"], ip="", owner=invite["slug"], pending=True,
                extra={"device": parse_device_name(invite["name"])[1] if parse_device_name(invite["name"]) else invite["name"]}))
        if invites != (db.kv_get("vpn_invitations", {}) or {}):
            self._save_invitations(invites)
        return by_person, unmatched

    def tv_apps(self, person: Any) -> list[str]:
        """The apps this person's TV devices may open: the TV apps the person may open (an admin: all of them)."""
        rights = set(self.apps) if person["is_admin"] else set(db.grants_of(person["id"]))
        return [app_id for app_id in self.config.tv_apps if app_id in self.apps and app_id in rights]

    async def sync_access(self, *, dry_run: bool = False, reason: str = "auto") -> dict[str, Any]:
        """Rebuild the proxy allow-lists from the database. Returns a report (also stored for the Status page)."""
        async with self._sync_lock:
            report: dict[str, Any] = {"ts": time.time(), "ok": False, "reason": reason, "changed": [], "warnings": []}
            people = db.people()
            if not people:
                # Nobody configured yet: touch nothing and do not alert.
                report.update(error=t("sync.no_people"), skipped=True)
                if not dry_run:
                    db.kv_set("last_sync", report)
                return report
            try:
                by_person, unmatched = await self.devices_by_person()
                known = {p["slug"] for p in people}
                admin_ips: set[str] = set()
                allowed: dict[str, set[str]] = {}
                for person in people:
                    devices = [d for d in by_person.get(person["slug"], []) if d.ip]
                    tvs = {d.ip for d in devices if d.extra.get("tv")}
                    ips = {d.ip for d in devices} - tvs
                    # A TV opens the TV apps its owner may open, nothing else, even an admin's TV
                    for app_id in self.tv_apps(person):
                        allowed.setdefault(app_id, set()).update(tvs)
                    if person["is_admin"]:
                        admin_ips |= ips
                        continue
                    for app_id in db.grants_of(person["id"]):
                        allowed.setdefault(app_id, set()).update(ips)
                report["warnings"] += [t("sync.warn_unmatched", name=d.name) for d in unmatched]
                report["warnings"] += [t("sync.warn_unknown", slug=s) for s in sorted(set(by_person) - known)]
                if not admin_ips:
                    raise ServiceError(t("sync.safety"), "sync.no_admin_device")
                result = await self.proxy.apply(AccessPolicy(admin_ips, allowed, self.site_for_host), dry_run=dry_run)
                report.update(ok=True, changed=result.changed, sites=result.sites)
                report["warnings"] += list(dict.fromkeys(result.warnings))
            except Exception as e:
                report["error"] = error_message(e)
                log.warning("access sync failed: %s", report["error"])
            if not dry_run:
                await self._record_sync(report)
            return report

    async def _record_sync(self, report: dict[str, Any]) -> None:
        db.kv_set("last_sync", report)
        if report["ok"]:
            db.kv_set("sync_failures", 0)
            if report["changed"]:
                db.audit("sync", ", ".join(report["changed"]), report["reason"])
            return
        failures = db.kv_get("sync_failures", 0) + 1
        db.kv_set("sync_failures", failures)
        if failures == SYNC_ALERT_AFTER:
            await self.alert_admin(t("alerts.sync_failing"), report.get("error", ""))

    async def alert_admin(self, subject: str, detail: str) -> None:
        if not self.mail or not self.mail.configured():
            return
        try:
            html = render("emails/alert.html", subject=subject, detail=detail, owner=self.config.owner)
            await self.mail.send(self.mail.admin_address, f"[HomeRoster] {subject}", html,
                                 f"{subject}\n\n{detail}\n\n{t('alerts.footer')}", sender=self.sender())
        except ServiceError as e:
            log.warning("could not send the alert e-mail: %s", e)

    # ================================================================== app accounts

    async def ensure_account(self, pid: int, app_id: str, password: str | None) -> Account:
        """Return the person's account in ``app_id``, creating it (and its parent's account) when needed."""
        existing = self._account(db.accounts_of(pid).get(app_id))
        if existing:
            return existing
        app = self.app(app_id)
        person = self.person(pid)
        parent = await self.ensure_account(pid, app.parent, password) if app.parent else None
        app.check_new(person, password)
        account = await app.create(person, password if app.manages_password else None, parent)
        db.link_account(pid, app_id, account.external_id, account.login)
        if app.manages_password and password:
            vault.remember(pid, app_id, password)
        await self._set_language(app, account, person.language)
        return account

    @staticmethod
    async def _set_language(app: AppConnector, account: Account, language: str) -> bool:
        """Best effort: a language the app refuses never fails the account it belongs to."""
        if not app.supports_language:
            return False
        try:
            await app.set_language(account, language)
            return True
        except Exception as e:
            log.info("%s: language not applied (%s)", app.label, error_message(e))
            return False

    async def apply_language(self, pid: int) -> list[str]:
        """Push the person's language to every linked account that stores one. Returns the apps updated."""
        person = self.person(pid)
        done = []
        for app_id, row in db.accounts_of(pid).items():
            app = self.apps.get(app_id)
            if app and await self._set_language(app, self._account(row), person.language):  # type: ignore[arg-type]
                done.append(app.label)
        return done

    async def apply_language_to_all(self, app_id: str) -> list[tuple[str, str]]:
        """Push each person's language to their account in one app. Returns (login, error or "") per account."""
        app = self.app(app_id)
        if not app.supports_language:
            raise ServiceError(app.label, "errors.unsupported")
        results = []
        for row in db.people():
            account = self._account(db.accounts_of(row["id"]).get(app_id))
            if not account:
                continue
            try:
                await app.set_language(account, row["language"])
                results.append((account.login, ""))
            except Exception as e:  # one failing account must not stop the others
                results.append((account.login, error_message(e)))
        return results

    # A person's access to an app is two independent things:
    # - the access (``grants``): their VPN devices may open the app's URL through the reverse proxy;
    # - the account, in the app itself: created, then active or disabled (``accounts.status``).
    # Giving or removing the access never touches the account, and the reverse.

    async def create_account(self, pid: int, app_id: str, password: str | None) -> str:
        """Create the person's account in one app (and its parent's). Returns a short message."""
        if app_id in db.accounts_of(pid):
            return t("accounts.already_linked")
        await self.ensure_account(pid, app_id, password)
        app = self.app(app_id)
        return t("accounts.created_via", app=self.app(app.parent).label) if app.parent else t("accounts.created")

    def needs_password(self, pid: int, app_id: str) -> bool:
        """Creating the person's account in the app needs a password: it, or a parent without an account yet,
        has its own."""
        if app_id in db.accounts_of(pid):
            return False
        app = self.app(app_id)
        return app.manages_password or bool(app.parent and self.needs_password(pid, app.parent))

    def signs_in_through(self, app_id: str) -> str | None:
        """The app whose account the person signs in with when it has no password of its own (Seerr and
        Streamystats: Jellyfin), else None."""
        app = self.app(app_id)
        return app.parent if app.parent and not app.manages_password else None

    def account_state(self, pid: int, app_id: str, accounts: dict[str, Any] | None = None) -> str:
        """``none``, ``active`` or ``disabled``: whether the person can sign in to the app. An app signing in
        through another one (Seerr through Jellyfin) is disabled when that account is."""
        accounts = db.accounts_of(pid) if accounts is None else accounts
        through = self.signs_in_through(app_id)
        row = accounts.get(app_id)
        parent = self.account_state(pid, through, accounts) if through else "none"
        if row is None and parent == "none":
            return "none"
        if (row is not None and row["status"] == "disabled") or parent == "disabled":
            return "disabled"
        return "active"

    def can_disable(self, app_id: str) -> bool:
        """The account button is offered: the app disables an account without deleting it."""
        return self.app(app_id).supports_disable and not self.signs_in_through(app_id)

    async def set_account_enabled(self, pid: int, app_id: str, enabled: bool) -> str:
        """Disable or re-enable the person's account in the app itself. The proxy access is not touched.

        Raises ServiceError when there is no account, or when the app cannot disable one without deleting it
        (enabling such an account only clears a "disabled" left by an older HomeRoster)."""
        app = self.app(app_id)
        row = db.accounts_of(pid).get(app_id)
        if not row:
            raise ServiceError(app.label, "errors.no_account")
        if app.supports_disable:
            await app.set_enabled(self._account(row), enabled)  # type: ignore[arg-type]
        elif not enabled:
            through = self.signs_in_through(app_id)
            if through:
                raise ServiceError(app.label, "errors.disable_through", app=self.app(through).label)
            raise ServiceError(app.label, "errors.cannot_disable")
        db.set_account_status(pid, app_id, "active" if enabled else "disabled")
        db.audit("account_enabled" if enabled else "account_disabled", f"{self.person(pid).slug} → {app_id}",
                 row["login"])
        return t("accounts.enabled") if enabled else t("accounts.disabled")

    async def grant(self, pid: int, app_id: str, password: str | None = None) -> dict[str, Any]:
        """Give the access: the person's devices may open the app's URL.

        Without an account yet, it is created when it can be (``password`` given, or none needed: Seerr with a
        Jellyfin account). An account disabled in the app stays disabled: ``account`` in the result says so."""
        out: dict[str, Any] = {"app": app_id, "ok": True, "message": t("accounts.access_given")}
        self.app(app_id)
        db.set_grants(pid, db.grants_of(pid) | {app_id})
        if app_id not in db.accounts_of(pid) and (password or not self.needs_password(pid, app_id)):
            try:
                out["message"] += f", {await self.create_account(pid, app_id, password)}"
            except Exception as e:
                out.update(ok=False, message=error_message(e))
        sync = await self.sync_access(reason=f"grant {app_id}")
        out["account"] = self.account_state(pid, app_id)
        db.audit("grant_added", f"{self.person(pid).slug} → {app_id}", out["message"], out["ok"] and sync["ok"])
        return {**out, "sync": sync}

    async def revoke(self, pid: int, app_id: str) -> dict[str, Any]:
        """Remove the access: the person's devices can no longer open the app's URL. The account is not
        touched (disable it with ``set_account_enabled``)."""
        self.app(app_id)
        db.set_grants(pid, db.grants_of(pid) - {app_id})
        sync = await self.sync_access(reason=f"revoke {app_id}")
        message = t("accounts.access_cut")
        db.audit("grant_removed", f"{self.person(pid).slug} → {app_id}", message, sync["ok"])
        return {"app": app_id, "ok": sync["ok"], "message": message if sync["ok"] else sync.get("error", ""), "sync": sync}

    async def reset_password(self, pid: int, app_ids: list[str], password: str) -> list[dict[str, Any]]:
        """Overwrite the password in the selected apps. Apps signing in through a parent follow it."""
        accounts = db.accounts_of(pid)
        results = []
        for app_id in app_ids:
            app = self.app(app_id)
            row = accounts.get(app_id)
            if not app.manages_password:
                results.append({"app": app_id, "label": app.label, "ok": True,
                                "message": t("accounts.follows", app=self.app(app.parent).label if app.parent else "—")})
                continue
            if not row:
                results.append({"app": app_id, "label": app.label, "ok": False, "message": t("accounts.none")})
                continue
            try:
                await app.set_password(self._account(row), password)  # type: ignore[arg-type]
                vault.remember(pid, app_id, password)
                results.append({"app": app_id, "label": app.label, "ok": True, "message": t("accounts.password_replaced")})
            except Exception as e:
                results.append({"app": app_id, "label": app.label, "ok": False, "message": error_message(e)})
        db.audit("password_reset", self.person(pid).slug,
                 ", ".join(f"{r['app']}:{'ok' if r['ok'] else 'error'}" for r in results), all(r["ok"] for r in results))
        return results

    def known_passwords(self, pid: int) -> list[dict[str, Any]]:
        """The passwords HomeRoster gave the person, one entry per different password: {"app": the first app id
        using it, "apps": every label signing in with it, "password"}."""
        known = vault.recall(pid)
        entries: dict[str, dict[str, Any]] = {}
        for app in self.apps.values():
            if app.id in known:
                entry = entries.setdefault(known[app.id], {"app": app.id, "apps": [], "password": known[app.id]})
                entry["apps"] += [app.label] + [c.label for c in self.apps.values() if self.signs_in_through(c.id) == app.id]
        return list(entries.values())

    async def link_existing(self, pid: int) -> list[str]:
        """Link the accounts that already exist in the apps (people created before HomeRoster)."""
        person = self.person(pid)
        found: list[str] = []
        for app in self.apps.values():  # parents first
            accounts = db.accounts_of(pid)
            if app.id in accounts:
                continue
            parent = self._account(accounts.get(app.parent)) if app.parent else None
            if app.parent and not parent:
                continue
            try:
                account = await app.find(person, parent)
            except ServiceError as e:
                found.append(f"{app.label} ({e.message})")
                continue
            if account:
                db.link_account(pid, app.id, account.external_id, account.login)
                found.append(app.label)
        db.audit("accounts_linked", person.slug, ", ".join(found) or "—")
        return found

    async def unmanaged_accounts(self) -> list[dict[str, Any]]:
        """Per app that can list its accounts: those linked to nobody in HomeRoster (created in the app itself)."""
        linked = {(r["app"], str(r["external_id"])) for r in db.query("SELECT app, external_id FROM accounts")}

        async def listing(app: AppConnector) -> dict[str, Any] | None:
            try:
                found = await asyncio.wait_for(app.accounts(), PROBE_TIMEOUT)
            except TimeoutError:
                return {"app": app, "error": t("errors.timeout"), "accounts": []}
            except Exception as e:
                return {"app": app, "error": error_message(e), "accounts": []}
            if found is None:
                return None
            return {"app": app, "error": "",
                    "accounts": sorted((a for a in found if (app.id, str(a.external_id)) not in linked),
                                       key=lambda a: a.login.lower())}

        return [r for r in await asyncio.gather(*(listing(a) for a in self.apps.values())) if r]

    async def adopt_account(self, app_id: str, external_id: str, pid: int) -> str:
        """Link an account found in the app to a person, grant them the app, then look for their other accounts.

        Returns the account's login. Raises ServiceError when the account is gone or the person has one already."""
        app = self.app(app_id)
        person = self.person(pid)
        if app_id in db.accounts_of(pid):
            raise ServiceError(app.label, "orphans.person_has_one", name=person.name)
        account = next((a for a in await app.accounts() or [] if str(a.external_id) == external_id), None)
        if account is None:
            raise ServiceError(app.label, "orphans.gone")
        db.link_account(pid, app_id, str(account.external_id), account.login)
        db.set_grants(pid, db.grants_of(pid) | {app_id})
        db.audit("account_adopted", person.slug, f"{app.label}: {account.login}")
        await self.link_existing(pid)  # the apps signing in through this one (Seerr through Jellyfin)
        return account.login

    # ================================================================== devices

    async def add_device(self, pid: int, device: str) -> Device:
        person = self.person(pid)
        self._devices = None
        created = await self.vpn.create_device(device_name(person.slug, device), person)
        if created.pending:
            self._remember(created, person.slug)
        await self.sync_access(reason=f"device {device} added")
        db.audit("device_added", created.name, created.ip)
        return created

    async def person_device(self, pid: int, device_id: str) -> Device:
        person = self.person(pid)
        by_person, _ = await self.devices_by_person()
        device = next((d for d in by_person.get(person.slug, []) if d.id == device_id), None)
        if not device:
            raise ServiceError(self.vpn.label, "errors.device_not_owned")
        return device

    async def device_access(self, pid: int, device_id: str) -> tuple[str, str]:
        """Name and what the QR code holds: the WireGuard file, or the invitation of a pending device."""
        device = await self.person_device(pid, device_id)
        if device.pending:
            return device.name, self._invitations()[device_id]["invite"]
        return device.name, await self.vpn.client_config(device_id)

    async def send_device_config(self, pid: int, device_id: str) -> str:
        """E-mail the person one device's access: its WireGuard file attached, never as a QR code; or, for a device
        not joined yet (invitation VPNs), the invitation and its QR code."""
        row = db.person_by_id(pid)
        if row is None:
            raise ServiceError("HomeRoster", "errors.person_missing")
        person, lang = self._person(row), row["language"]
        if not person.email:
            raise ServiceError(t("steps.email"), "errors.no_email")
        if not self.mail or not self.mail.configured():
            raise ServiceError(t("steps.email"), "errors.not_configured")
        device = await self.person_device(pid, device_id)
        name, access = await self.device_access(pid, device_id)
        label = device.extra["device"]
        files, images = [], []
        if device.pending:
            filename = (re.sub(r"[^a-z0-9_-]+", "-", label.lower()).strip("-") or "vpn") + ".txt"
            png = io.BytesIO()
            segno.make(access, error="m").save(png, kind="png", scale=8, border=4)
            images = [InlineImage("qr", png.getvalue())]
        else:
            files = [f for f in await self.vpn_files(pid) if f["id"] == device_id]  # named as in the welcome e-mail
            filename = files[0]["file"]
        subject = t("email.device.title", lang, device=label)  # the sender's name already says whose server
        ctx = {"person": person, "owner": self.config.owner, "device": label, "vpn_app": self.vpn.client_app,
               "invite": access if device.pending else "", "filename": filename, "files": files,
               "qr_src": images[0].src if images else "",
               "rtl": t("_meta.direction", lang) == "rtl", "subject": subject}
        await self.mail.send(person.email, subject, render("emails/device.html", lang=lang, **ctx),
                             render("emails/device.txt", lang=lang, **ctx), images,
                             [Attachment(filename, access.encode())], sender=self.sender(lang))
        db.audit("config_sent", name, person.email)
        return t("email.device.sent", name=name, email=person.email)

    async def send_password(self, pid: int, app_id: str) -> str:
        """E-mail the person, in clear text, the password ``app_id`` was given in HomeRoster (admin's click only)."""
        row = db.person_by_id(pid)
        if row is None:
            raise ServiceError("HomeRoster", "errors.person_missing")
        person, lang = self._person(row), row["language"]
        if not person.email:
            raise ServiceError(t("steps.email"), "errors.no_email")
        if not self.mail or not self.mail.configured():
            raise ServiceError(t("steps.email"), "errors.not_configured")
        known = next((k for k in self.known_passwords(pid) if k["app"] == app_id), None)
        if not known:
            raise ServiceError(t("steps.email"), "person.password_unknown")
        # Only the apps the person can really open and sign in to with it
        rights = set(self.apps) if row["is_admin"] else db.grants_of(pid)
        same = {a for a, password in vault.recall(pid).items() if password == known["password"]}
        labels = [a.label for a in self.apps.values() if a.id in rights and self.has_account(pid, a.id)
                  and (a.id in same or self.signs_in_through(a.id) in same)]
        labels = labels or [self.app(app_id).label]
        subject = t("email.welcome.password_title", lang)
        ctx = {"person": person, "owner": self.config.owner, "password": known["password"], "apps": labels,
               "rtl": t("_meta.direction", lang) == "rtl", "subject": subject}
        await self.mail.send(person.email, subject, render("emails/password.html", lang=lang, **ctx),
                             render("emails/password.txt", lang=lang, **ctx), sender=self.sender(lang))
        db.audit("password_sent", person.slug, f"{', '.join(labels)} → {person.email}")
        return t("email.password.sent", email=person.email)

    async def delete_device(self, pid: int, device_id: str) -> str:
        device = await self.person_device(pid, device_id)
        await self._delete_devices([device])
        await self.sync_access(reason="device removed")
        db.audit("device_removed", device.name)
        return device.name

    async def _delete_devices(self, devices: list[Device]) -> None:
        invites = self._invitations()
        for device in devices:
            invites.pop(device.id, None)
        self._save_invitations(invites)
        self._devices = None
        await self.vpn.delete_devices([d.id for d in devices])

    # ================================================================== full creation (live job)

    def plan_steps(self, app_ids: set[str], send_email: bool) -> list[dict[str, Any]]:
        steps = [{"key": "vpn", "label": t("steps.vpn")}, {"key": "access", "label": t("steps.access")}]
        steps += [{"key": a.id, "label": t("steps.account", app=a.label)} for a in self.apps.values() if a.id in app_ids]
        if send_email:
            steps.append({"key": "email", "label": t("steps.email")})
        return [{**s, "status": "pending", "message": ""} for s in steps]

    @property
    def default_devices(self) -> list[str]:
        """The VPN devices of a new person. One invitation is enough for the VPNs people join by signing in."""
        return self.config.default_devices[:1] if self.vpn.invite_only else self.config.default_devices

    async def run_creation(self, job_id: str, pid: int, password: str, app_ids: set[str], devices: list[str],
                           send_email: bool) -> None:
        job = db.job_get(job_id)
        steps: list[dict[str, Any]] = job["steps"] if job else []
        result: dict[str, Any] = {"person_id": pid}
        person = self.person(pid)

        def mark(key: str, status: str, message: str = "") -> None:
            for s in steps:
                if s["key"] == key:
                    s.update(status=status, message=message)
            db.job_update(job_id, steps=steps)

        async def step(key: str, action: Callable[[], Awaitable[str]]) -> None:
            mark(key, "running")
            try:
                mark(key, "ok", await action() or "")
            except Exception as e:
                mark(key, "error", error_message(e))

        async def do_vpn() -> str:
            done, failed = [], []
            for device in devices:  # one failing device does not prevent the others
                self._devices = None
                try:
                    created = await self.vpn.create_device(device_name(person.slug, device), person)
                except Exception as e:
                    failed.append(f"{device}: {error_message(e)}")
                    continue
                if created.pending:
                    self._remember(created, person.slug)
                if not done:  # the QR code shown on the job page
                    result.update(device_id=created.id, device_name=created.name, device_ip=created.ip)
                done.append(f"{created.name} · {created.ip}" if created.ip
                            else t("person.invitation_ready", name=created.name))
            self._devices = None
            if failed:
                raise ServiceError(self.vpn.label, "errors.raw", text=" / ".join(failed + done))
            return " / ".join(done)

        async def do_access() -> str:
            report = await self.sync_access(reason=f"creation of {person.slug}")
            if not report["ok"]:
                raise ServiceError(t("steps.access"), "errors.raw", text=report.get("error", ""))
            labels = [a.label for a in self.apps.values() if a.id in app_ids]
            return t("steps.access_ok", apps=", ".join(labels) or "—")

        await step("vpn", do_vpn)
        await step("access", do_access)
        for app_id in [a for a in self.apps if a in app_ids]:
            await step(app_id, lambda app_id=app_id: self.create_account(pid, app_id, password))
        if send_email:
            await step("email", lambda: self.send_welcome(pid))
        ok = all(s["status"] == "ok" for s in steps)
        db.job_update(job_id, steps=steps, status="done" if ok else "partial", result=result)
        db.audit("person_created", person.slug, ", ".join(f"{s['key']}:{s['status']}" for s in steps), ok)

    # ================================================================== welcome e-mail

    async def logo(self, app_id: str | None = None) -> InlineImage | None:
        """The homelab's logo (``app_id`` None) or an app's, ready to embed; None when there is none."""
        if app_id is None:
            setting, fallback, cid = self.config.logo, None, "homelab"
            if not setting:
                return None
        else:
            app = self.app(app_id)
            setting, fallback, cid = app.logo, app.fallback_logo, f"app-{app_id}"
        data, url = await logos.resolve(setting, cache_dir=Path(self.config.data_dir) / "logos", fallback=fallback)
        return InlineImage(cid, data, logos.image_type(data) or "png", url) if data else None

    async def vpn_files(self, pid: int) -> list[dict[str, str]]:
        """The WireGuard files the welcome e-mail carries, one per device: {"id", "device", "kind", "file"}.
        None for the invitation VPNs. ``kind``: phone, laptop, tv or other (how the e-mail calls the device)."""
        if self.vpn.invite_only:
            return []
        by_person, _ = await self.devices_by_person()
        files: list[dict[str, str]] = []
        for device in by_person.get(self.person(pid).slug, []):
            label = device.extra["device"]
            # WireGuard only imports ".conf" files, named with 15 characters at most.
            stem = f"vpn_{re.sub(r'[^a-z0-9_-]+', '-', label.lower()).strip('-')}"
            name, n = stem[:15], 2
            while any(f["file"] == f"{name}.conf" for f in files):
                name, n = f"{stem[:14 - len(str(n))]}_{n}", n + 1
            kind = "tv" if device.extra["tv"] else label if label in ("phone", "laptop") else "other"
            files.append({"id": device.id, "device": label, "kind": kind, "file": f"{name}.conf"})
        return files

    async def welcome_message(self, pid: int, new_app: str | None = None,
                              files: list[dict[str, str]] | None = None) -> tuple[str, str, str, list[InlineImage]]:
        """Subject, HTML, text and inline images of the welcome e-mail, in the person's language.

        ``files``: the attached WireGuard files (``vpn_files``); without any, step 2 explains the QR code.
        ``new_app``: the e-mail announcing an app just given, shown first, before the person's other apps."""
        row = db.person_by_id(pid)
        if row is None:
            raise ServiceError("HomeRoster", "errors.person_missing")
        person, lang = self._person(row), row["language"]
        grants, accounts = db.grants_of(pid), db.accounts_of(pid)
        apps, images = [], []
        homelab_logo = await self.logo()
        if homelab_logo:
            images.append(homelab_logo)
        for app in self.apps.values():
            if app.id not in grants and not row["is_admin"]:
                continue
            account = accounts.get(app.id) or (accounts.get(app.parent) if app.parent else None)
            image = await self.logo(app.id)
            if image:
                images.append(image)
            apps.append({
                "id": app.id, "label": app.label, "description": localized(app.description, lang),
                "url": app.public_url, "login": account["login"] if account else app.default_login(person),
                "via": self.app(app.parent).label if app.parent else "", "color": app.color,
                "logo_src": image.src if image else "",
                # shown at its own proportions inside a 44 px square: a wide logo such as Nextcloud's is not squashed
                "logo_size": logos.fit(image.data, 44) if image else (44, 44),
                "new": app.id == new_app,
            })
        apps.sort(key=lambda a: not a["new"])  # stable: the new app first, the others keep their order
        new_label = self.app(new_app).label if new_app else ""
        subject = (t("email.new_app.subject", lang, app=new_label) if new_app
                   else t("email.welcome.subject", lang, owner=self.config.owner))
        ctx = {"person": person, "apps": apps, "owner": self.config.owner, "domain": self.config.domain,
               "vpn_app": self.vpn.client_app, "vpn_invite": self.vpn.invite_only,
               "vpn_links": self.vpn.client_links, "files": files or [],
               # A TV has its own file: told to those who may watch on one and have none yet
               "ask_tv_apps": [] if any(f["kind"] == "tv" for f in files or []) else
                              [self.app(a).label for a in self.tv_apps(row)],
               "homelab_logo_src": homelab_logo.src if homelab_logo else "",
               "homelab_logo_size": logos.fit(homelab_logo.data, 52) if homelab_logo else (52, 52),
               "rtl": t("_meta.direction", lang) == "rtl", "subject": subject, "new_app": new_label}
        html = render("emails/welcome.html", lang=lang, **ctx)
        text = render("emails/welcome.txt", lang=lang, **ctx)
        return subject, html, text, images

    async def send_welcome(self, pid: int, new_app: str | None = None) -> str:
        """The welcome e-mail with the VPN file of each device attached, or with ``new_app`` the e-mail announcing
        an app just given. A file that cannot be read does not prevent the e-mail: the answer names it."""
        person = self.person(pid)
        if not person.email:
            raise ServiceError(t("steps.email"), "errors.no_email")
        if not self.mail:
            raise ServiceError(t("steps.email"), "errors.not_configured")
        files, attachments, missing = [], [], []
        if not new_app:
            try:
                candidates = await self.vpn_files(pid)
            except ServiceError as e:
                candidates, missing = [], [str(e)]
            for file in candidates:
                try:
                    attachments.append(Attachment(file["file"], (await self.vpn.client_config(file["id"])).encode()))
                    files.append(file)
                except ServiceError as e:
                    missing.append(f"{file['device']} ({e.message})")
        subject, html, text, images = await self.welcome_message(pid, new_app, files)
        await self.mail.send(person.email, subject, html, text, images, attachments,
                             sender=self.sender(person.language))
        detail = f"{new_app} → {person.email}" if new_app else ", ".join([person.email, *(f["file"] for f in files)])
        db.audit("new_app_sent" if new_app else "welcome_sent", person.slug, detail)
        sent = t("email.sent_to", email=person.email)
        return f"{sent} · {t('email.welcome.not_attached', devices=', '.join(missing))}" if missing else sent

    def has_account(self, pid: int, app_id: str) -> bool:
        """The person can sign in to the app: their own account, or the one of the app it signs in through,
        not disabled."""
        app = self.app(app_id)
        if app.parent and app_id not in db.accounts_of(pid):
            return self.has_account(pid, app.parent)
        return self.account_state(pid, app_id) == "active"

    # ================================================================== removal

    async def delete_person(self, pid: int, *, delete_accounts: bool) -> list[dict[str, Any]]:
        person = self.person(pid)
        results = []
        try:
            by_person, _ = await self.devices_by_person()
            own = by_person.get(person.slug, [])
            await self._delete_devices(own)
            results.append({"label": t("people.devices"), "ok": True, "message": t("people.devices_deleted", n=len(own))})
        except Exception as e:
            results.append({"label": t("people.devices"), "ok": False, "message": error_message(e)})
        # Remembered before anything is erased: a crash, a restart or a failing app never leaves data behind.
        ids = db.delete_person(pid, self._to_erase(pid) if delete_accounts else [], ERASE_FIRST_RETRY)
        sync = await self.sync_access(reason=f"removal of {person.slug}")
        results.append({"label": t("steps.access"), "ok": sync["ok"],
                        "message": t("sync.rebuilt") if sync["ok"] else sync.get("error", "")})
        results += [r for r in [await self._erase(i) for i in ids] if r]
        db.audit("person_deleted", person.slug,
                 ", ".join(f"{r['label']}:{'ok' if r['ok'] else 'error'}" for r in results), all(r["ok"] for r in results))
        return results

    def _to_erase(self, pid: int) -> list[tuple[str, str, str, bool]]:
        """The person's app accounts, children before parents. Apps mirroring their parent come after it (deleted
        before, their data comes back), even never given: they are looked up from the parent's account."""
        accounts = db.accounts_of(pid)
        found = []
        for app in sorted(reversed(list(self.apps.values())), key=lambda a: a.mirrors_parent):
            row, linked = accounts.get(app.id), True
            if row is None and app.mirrors_parent and app.parent:
                row, linked = accounts.get(app.parent), False
            if row is not None:
                found.append((app.id, row["external_id"], row["login"], linked))
        return found

    async def _erase(self, erasure_id: int) -> dict[str, Any] | None:
        """Erase one account of a deleted person. It stays in ``db.erasures`` until the app confirms it is gone.
        Returns the step's result, None when there was nothing to do."""
        row = db.erasure(erasure_id)
        if row is None or erasure_id in _erasing:
            return None
        app = self.apps.get(row["app"])
        label = app.label if app else row["app"]
        _erasing.add(erasure_id)
        try:
            if app is None:
                raise ServiceError(label, "errors.unknown_app")
            if app.mirrors_parent and any(e["app"] == app.parent and e["slug"] == row["slug"] for e in db.erasures()):
                raise ServiceError(label, "errors.erase_after", app=self.app(app.parent or "").label)
            account: Account | None = Account(row["external_id"], row["login"])
            if not row["linked"]:
                account = await app.find(Person(0, row["slug"], row["name"], "", self.config.language), account)
            if account:
                await app.delete(account)
            db.erasure_done(erasure_id)
            return {"label": label, "ok": True, "message": t("accounts.deleted")} if account else None
        except Exception as e:
            message = error_message(e)
            log.warning("%s: %s not erased yet (%s)", label, row["slug"], message)
            db.erasure_failed(erasure_id, message, min(60.0 * 2 ** min(row["attempts"], 20), ERASE_RETRY_MAX))
            return {"label": label, "ok": False, "message": f"{message} ({t('accounts.erase_retry')})"}
        finally:
            _erasing.discard(erasure_id)

    async def retry_erasures(self, *, force: bool = False) -> int:
        """Try the pending erasures that are due (all of them with ``force``). Returns how many are left."""
        for row in db.erasures():
            if not force and row["next_try"] > time.time():
                continue
            result = await self._erase(row["id"])
            if result is None:
                continue
            if result["ok"]:
                db.audit("data_erased", row["slug"], result["label"])
            elif row["attempts"] + 1 == ERASE_ALERT_AFTER:
                db.audit("data_erased", row["slug"], f"{result['label']}: {result['message']}", False)
                await self.alert_admin(t("alerts.erase_failing", name=row["name"], app=result["label"]),
                                       result["message"])
        return len(db.erasures())

    # ================================================================== bulk import

    def export_toml(self) -> str:
        """Everybody and their apps, in the import format: importing it back changes nothing."""
        people = db.people()
        admins = [p["slug"] for p in people if p["is_admin"]]
        lines = [f"admins = {_toml_list(admins)}", "", "[users]"]
        order = list(self.apps)
        for p in sorted(people, key=lambda p: p["slug"]):
            apps = sorted(db.grants_of(p["id"]), key=lambda a: (order.index(a) if a in order else len(order), a))
            if apps or not p["is_admin"]:
                lines.append(f"{p['slug']} = {_toml_list(apps)}")
        return "\n".join(lines) + "\n"

    def plan_import(self, text: str) -> dict[str, Any]:
        """What importing ``text`` would change, without writing anything.

        ``admins = ["alex"]`` and a ``[users]`` table ``bob = ["jellyfin"]``. Each person listed gets exactly
        these apps and is an admin only when in ``admins``; the people not listed are left as they are.
        Returns {"changes": [{slug, name, new, admin, was_admin, added, removed}], "unchanged": [slug],
        "ignored": ["slug:app"]}. Raises ValueError for unreadable content or an invalid login.
        """
        data = tomllib.loads(text)
        admins = {str(a).strip().lower() for a in data.get("admins", [])}
        table = data.get("users") or {}
        if not isinstance(table, dict) or not all(isinstance(v, list) for v in table.values()):
            raise ValueError(t("settings.import_bad_users"))
        users = {str(k).strip().lower(): {str(a) for a in v} for k, v in table.items()}
        bad = sorted(slug for slug in admins | set(users) if not SLUG_RE.match(slug))
        if bad:
            raise ValueError(t("settings.import_bad_slug", slugs=", ".join(bad)))
        changes: list[dict[str, Any]] = []
        unchanged: list[str] = []
        ignored: list[str] = []
        for slug in sorted(admins | set(users)):
            apps = {a for a in users.get(slug, set()) if a in self.apps}
            ignored += [f"{slug}:{a}" for a in sorted(users.get(slug, set()) - apps)]
            existing = db.person_by_slug(slug)
            before = db.grants_of(existing["id"]) if existing else set()
            change = {"slug": slug, "name": existing["display_name"] if existing else slug.replace("_", " ").title(),
                      "new": existing is None, "admin": slug in admins,
                      "was_admin": bool(existing and existing["is_admin"]), "apps": sorted(apps),
                      "added": sorted(apps - before), "removed": sorted(before - apps)}
            if existing and change["admin"] == change["was_admin"] and apps == before:
                unchanged.append(slug)
            else:
                changes.append(change)
        return {"changes": changes, "unchanged": unchanged, "ignored": ignored}

    def import_toml(self, text: str) -> dict[str, list[str]]:
        """Apply ``plan_import(text)``: create the new people, set the rights and admin status of the others."""
        plan = self.plan_import(text)
        created: list[str] = []
        updated: list[str] = []
        for change in plan["changes"]:
            existing = db.person_by_slug(change["slug"])
            if existing:
                pid = existing["id"]
                db.run("UPDATE people SET is_admin = ?, updated_at = ? WHERE id = ?",
                       (1 if change["admin"] else 0, time.time(), pid))
                updated.append(change["slug"])
            else:
                pid = db.create_person(change["slug"], change["name"], language=self.config.language,
                                       is_admin=change["admin"])
                created.append(change["slug"])
            db.set_grants(pid, set(change["apps"]))
        db.audit("import", "", f"created: {created} · updated: {updated} · ignored: {plan['ignored']}")
        return {"created": created, "updated": updated, "ignored": plan["ignored"]}

    # ================================================================== status

    def recent_health(self, max_age: float = HEALTH_MAX_AGE) -> list[dict[str, Any]] | None:
        """The last health report if it is younger than ``max_age`` seconds (no network)."""
        return self._health[1] if self._health and time.time() - self._health[0] < max_age else None

    async def health_all(self, *, max_age: float = 0) -> list[dict[str, Any]]:
        """Test every service at once. Each answer is waited for PROBE_TIMEOUT seconds at most; a report younger
        than ``max_age`` seconds is reused, so the Status page opens instantly."""
        recent = self.recent_health(max_age)
        if recent is not None:
            return recent

        async def check(kind: str, target: str, label: str, probe: Callable[[], Awaitable[Health]]) -> dict[str, Any]:
            try:
                health = await asyncio.wait_for(probe(), PROBE_TIMEOUT)
            except TimeoutError:
                health = Health(ok=False, message=t("errors.timeout"))
            except Exception as e:
                health = Health(ok=False, message=error_message(e))
            return {"kind": kind, "target": target, "label": label, "ok": health.ok, "version": health.version,
                    "message": health.message or (t("status.connected") if health.ok else "")}

        probes = [check("vpn", "vpn", self.vpn.label, self.vpn.health),
                  check("proxy", "proxy", self.proxy.label, self.proxy.health)]
        probes += [check("app", f"app-{app.id}", app.label, app.health) for app in self.apps.values()]
        if self.mail:
            probes.append(check("mail", "mail", self.mail.label, self.mail.health))
        report = list(await asyncio.gather(*probes))
        self._health = (time.time(), report)
        return report


def _toml_list(items: list[str]) -> str:
    """["a", "b"]: JSON strings are valid TOML basic strings."""
    return "[" + ", ".join(json.dumps(item) for item in items) + "]"
