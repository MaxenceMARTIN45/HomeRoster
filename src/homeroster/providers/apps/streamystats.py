"""Streamystats (Jellyfin statistics). Options: url, db_host, db_password, db_user, db_name, db_port, uses (jellyfin).

People sign in to Streamystats with their Jellyfin user name and password: there is no account to create,
Streamystats copies every Jellyfin user every minute. Giving the app only opens it on the reverse proxy.

Disabling an account: Streamystats has none of its own; people sign in with their Jellyfin account, so
disabling the Jellyfin account locks them out of Streamystats too.

Streamystats has no API to delete a user, and its sync never removes one: a person deleted from Jellyfin
would keep their name and history forever. HomeRoster therefore cleans its PostgreSQL database itself, in
one transaction, right after the Jellyfin account is deleted (before it, the sync would bring them back):
  sessions (playback history), activities (+ activity_locations), watchlists (+ watchlist_items),
  hidden_recommendations, user_merges where they were merged away, servers.excluded_user_ids, then the user
  (user_fingerprints, anomaly_events and merges into them follow by cascade).
This runs for everyone whose Jellyfin account HomeRoster deletes, granted Streamystats or not: Streamystats
records every Jellyfin user.

Database access, on the Streamystats host (a dedicated role, nothing else):
  CREATE ROLE homeroster LOGIN PASSWORD '...';
  GRANT CONNECT ON DATABASE streamystats TO homeroster;
  GRANT USAGE ON SCHEMA public TO homeroster;
  GRANT SELECT, DELETE ON users, sessions, activities, watchlists, hidden_recommendations, user_merges TO homeroster;
  GRANT SELECT, UPDATE (excluded_user_ids) ON servers TO homeroster;
plus ``listen_addresses`` and a ``pg_hba.conf`` line for HomeRoster's IP (see the README).
  GET /api/version (no auth)   -> {currentVersion}
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, ClassVar

from ..base import HttpService, ServiceError
from ..registry import register_app
from .base import Account, AppConnector, Person

#: One user's data, deleted in this order inside one transaction (``:id`` = the Jellyfin user id).
CLEANUP = (
    "DELETE FROM sessions WHERE user_id = :id OR user_server_id = :id",
    "DELETE FROM activities WHERE user_id = :id",
    "DELETE FROM watchlists WHERE user_id = :id",
    "DELETE FROM hidden_recommendations WHERE user_id = :id",
    "DELETE FROM user_merges WHERE source_user_id = :id",
    "UPDATE servers SET excluded_user_ids = array_remove(excluded_user_ids, :id) WHERE :id = ANY(excluded_user_ids)",
    "DELETE FROM users WHERE id = :id",
)


def jellyfin_id(value: str) -> str:
    """Streamystats stores the Jellyfin id as Jellyfin's JSON gives it: 32 lowercase hex, no dashes."""
    return str(value).replace("-", "").lower()


def pg_session(options: dict[str, Any]):  # pragma: no cover - needs a real PostgreSQL
    """Open a connection; returns (run(sql, **params) -> rows, close())."""
    import pg8000.native

    connection = pg8000.native.Connection(
        user=str(options.get("db_user") or "homeroster"), password=str(options.get("db_password") or ""),
        host=str(options.get("db_host")), port=int(options.get("db_port") or 5432),
        database=str(options.get("db_name") or "streamystats"), timeout=15)
    return connection.run, connection.close


@register_app("streamystats")
class Streamystats(AppConnector):
    default_label = "Streamystats"
    default_description: ClassVar[dict[str, str]] = {"en": "Viewing statistics", "fr": "Statistiques de visionnage"}
    default_color = "amber"
    default_icon = "heartbeat"
    default_logo = "streamystats"
    login_kind = "username"
    manages_password = False
    default_parent = "jellyfin"
    mirrors_parent = True
    #: Replaced by the tests with a fake database; returns (run, close).
    connect: ClassVar[Callable[[dict[str, Any]], Any]] = staticmethod(pg_session)

    def __init__(self, app_id: str, options: dict[str, Any], *, domain: str):
        super().__init__(app_id, options, domain=domain)
        self.http = HttpService(self.label, str(options.get("url") or ""))

    def _database(self, *statements: str, **params: Any) -> list[list[Any]]:
        """Run the statements in one transaction (all or nothing); returns the rows of the last one."""
        self.require("db_host", "db_password")
        try:
            run, close = type(self).connect(self.options)
        except Exception as e:
            raise ServiceError(self.label, "errors.database", detail=_reason(e)) from e
        try:
            run("START TRANSACTION")
            rows: list[list[Any]] = []
            for sql in statements:
                rows = run(sql, **{k: v for k, v in params.items() if f":{k}" in sql}) or []
            run("COMMIT")
            return rows
        except Exception as e:
            try:
                run("ROLLBACK")
            except Exception:
                pass
            raise ServiceError(self.label, "errors.database", detail=_reason(e)) from e
        finally:
            close()

    async def version(self) -> str:
        self.require("url", "db_host", "db_password")
        body = await self.http.request("GET", "/api/version") or {}
        await asyncio.to_thread(self._database, "SELECT count(*) FROM users")  # the role can read the users
        return str(body.get("currentVersion") or "") if isinstance(body, dict) else ""

    async def find(self, person: Person, parent: Account | None = None) -> Account | None:
        """The person's Streamystats user is their Jellyfin user, once the sync has copied it."""
        if not parent:
            return None
        user_id = jellyfin_id(parent.external_id)
        rows = await asyncio.to_thread(self._database, "SELECT id FROM users WHERE id = :id", id=user_id)
        return Account(user_id, parent.login) if rows else None

    async def create(self, person: Person, password: str | None, parent: Account | None = None) -> Account:
        if not parent:
            raise ServiceError(self.label, "errors.parent_required")
        # Nothing to create: Streamystats copies the Jellyfin user within a minute.
        return Account(jellyfin_id(parent.external_id), parent.login)

    async def delete(self, account: Account) -> None:
        await asyncio.to_thread(self._database, *CLEANUP, id=jellyfin_id(account.external_id))


def _reason(error: Exception) -> str:
    """PostgreSQL's own message when there is one (pg8000 puts a dict with "M" in args[0])."""
    first = error.args[0] if error.args else ""
    return str(first.get("M") or first) if isinstance(first, dict) else str(first or error.__class__.__name__)
