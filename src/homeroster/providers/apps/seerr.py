"""Seerr (Jellyseerr / Overseerr successor). Options: url, api_key (Settings > General), uses (jellyfin), permissions,
regions.

Accounts are imported from Jellyfin, so people sign in with their Jellyfin user name and password:
  POST /api/v1/user/import-from-jellyfin   {jellyfinUserIds: [id]}  -> [User]
  GET  /api/v1/user/jellyfin/{jellyfinId}                         -> User (when already imported)
  POST /api/v1/user/{id}/settings/main      {username, email}
  POST /api/v1/user/{id}/settings/permissions {permissions}     (bit field, see PERMISSIONS)
  DELETE /api/v1/user/{id} · GET /api/v1/status

Disabling an account: Seerr has no disabled state (only a permission bit field and a hard delete). People
sign in with their Jellyfin account: disabling that one locks them out of Seerr too. The person page shows
Seerr's account button greyed out and points to Jellyfin.

Permissions: every account HomeRoster creates gets ``permissions`` (names of PERMISSIONS, comma or space
separated, or a list), by default MEMBER: request movies and shows, approved at once (Radarr and Sonarr start
the download), see the recently added media, report an issue. Nothing that shows other people's requests,
issues or watchlists, nor who requested a media. ``permissions: seerr`` keeps Seerr's own default permissions.

Language: the person's language sets the interface language (``locale``) and the streaming country
(``streamingRegion``: which platforms Seerr shows a media is streaming on), at creation and when it changes.
REGIONS gives the country of each language; ``regions`` overrides it ("en=GB fr=BE", or a mapping in YAML).
"""

from __future__ import annotations

import logging
import re
from typing import Any, ClassVar

from ..base import HttpService, ServiceError
from ..registry import register_app
from .base import Account, AppConnector, Person

log = logging.getLogger(__name__)

SEERR_LOCALES = {"zh": "zh-CN", "pt": "pt-BR"}  # the others use the same code as HomeRoster
#: The streaming country of each HomeRoster language (ISO 3166-1, as Seerr's "Streaming Region").
REGIONS = {"en": "US", "fr": "FR", "es": "ES", "de": "DE", "it": "IT", "pt": "BR", "ru": "RU", "zh": "CN",
           "hi": "IN", "ar": "SA"}

#: Seerr's permission bits (server/lib/permissions.ts).
PERMISSIONS = {
    "admin": 2, "manage_settings": 4, "manage_users": 8, "manage_requests": 16, "request": 32, "vote": 64,
    "auto_approve": 128, "auto_approve_movie": 256, "auto_approve_tv": 512, "request_4k": 1024,
    "request_4k_movie": 2048, "request_4k_tv": 4096, "request_advanced": 8192, "request_view": 16384,
    "auto_approve_4k": 32768, "auto_approve_4k_movie": 65536, "auto_approve_4k_tv": 131072,
    "request_movie": 262144, "request_tv": 524288, "manage_issues": 1048576, "view_issues": 2097152,
    "create_issues": 4194304, "auto_request": 8388608, "auto_request_movie": 16777216,
    "auto_request_tv": 33554432, "recent_view": 67108864, "watchlist_view": 134217728,
    "manage_blocklist": 268435456, "view_blocklist": 1073741824,
}
#: A member's permissions: their own requests only, approved at once, and the recently added media.
MEMBER = ("request", "auto_approve", "recent_view", "create_issues")


@register_app("seerr")
class Seerr(AppConnector):
    default_label = "Seerr"
    default_description: ClassVar[dict[str, str]] = {"en": "Request a movie or a show", "fr": "Demander un film ou une série"}
    default_color = "indigo"
    default_icon = "ticket"
    supports_language = True
    default_logo = "seerr"
    default_data_kind = "requests"
    login_kind = "username"
    manages_password = False
    default_parent = "jellyfin"

    def __init__(self, app_id: str, options: dict[str, Any], *, domain: str):
        super().__init__(app_id, options, domain=domain)
        self.http = HttpService(self.label, str(options.get("url") or ""),
                                headers={"X-Api-Key": str(options.get("api_key") or "")})

    async def version(self) -> str:
        self.require("url", "api_key")
        self.permissions()  # a misspelled permission shows on the Status page, not at the first creation
        status = await self.http.request("GET", "/api/v1/status")
        await self.http.request("GET", "/api/v1/user", params={"take": 1})  # make sure the key works
        return str((status or {}).get("version", ""))

    async def _by_parent(self, parent_id: str) -> dict | None:
        try:
            user = await self.http.request("GET", f"/api/v1/user/jellyfin/{parent_id}")
        except ServiceError:
            return None
        return user if isinstance(user, dict) and user.get("id") else None

    async def find(self, person: Person, parent: Account | None = None) -> Account | None:
        if not parent:
            return None
        self.require("url", "api_key")
        user = await self._by_parent(parent.external_id)
        return Account(str(user["id"]), parent.login) if user else None

    async def create(self, person: Person, password: str | None, parent: Account | None = None) -> Account:
        if not parent:
            raise ServiceError(self.label, "errors.parent_required")
        self.require("url", "api_key")
        user = await self._by_parent(parent.external_id)
        if not user:
            created = await self.http.request("POST", "/api/v1/user/import-from-jellyfin",
                                              json={"jellyfinUserIds": [parent.external_id]}, expect=(200, 201))
            user = created[0] if isinstance(created, list) and created else await self._by_parent(parent.external_id)
        if not user:
            raise ServiceError(self.label, "errors.import_empty")
        # Seerr shows its own display name ("username" in its settings): the first name, not the Jellyfin login
        changes = {"username": person.name, **({"email": person.email} if person.email else {})}
        try:
            await self._save_main(str(user["id"]), **changes)
        except ServiceError:
            pass  # the account works without them; Seerr only uses them for display and notifications
        permissions = self.permissions()
        if permissions is not None:
            try:
                await self.http.request("POST", f"/api/v1/user/{user['id']}/settings/permissions",
                                        json={"permissions": permissions}, expect=(200, 204))
            except ServiceError as e:  # Seerr's owner (user 1) cannot be changed: it keeps every right
                log.warning("Seerr permissions of user %s not set: %s", user["id"], e)
        return Account(str(user["id"]), parent.login)

    def permissions(self) -> int | None:
        """The bit field of the ``permissions`` option (MEMBER when unset), None for "seerr" (keep its default)."""
        value = self.option("permissions") or MEMBER
        names = re.split(r"[\s,]+", value.strip().lower()) if isinstance(value, str) else [str(v).lower() for v in value]
        names = [n for n in names if n]
        if names == ["seerr"]:
            return None
        unknown = [n for n in names if n not in PERMISSIONS]
        if unknown:
            raise ServiceError(self.label, "errors.unknown_permissions", names=", ".join(unknown))
        return sum({PERMISSIONS[n] for n in names})

    async def _save_main(self, user_id: str, **changes: Any) -> None:
        """Seerr replaces every "main" setting on save: read them, change some, send them all back."""
        path = f"/api/v1/user/{user_id}/settings/main"
        settings = dict(await self.http.request("GET", path) or {})
        settings.update(changes)
        await self.http.request("POST", path, json=settings, expect=(200, 204))

    def regions(self) -> dict[str, str]:
        """REGIONS, with the ``regions`` option on top ("en=GB fr=BE" or a mapping)."""
        value = self.option("regions") or {}
        if isinstance(value, str):
            value = dict(pair.split("=", 1) for pair in re.split(r"[\s,]+", value.strip()) if "=" in pair)
        return {**REGIONS, **{str(k).strip().lower(): str(v).strip().upper() for k, v in value.items()}}

    async def set_language(self, account: Account, language: str) -> None:
        changes = {"locale": SEERR_LOCALES.get(language, language)}
        if region := self.regions().get(language):
            changes["streamingRegion"] = region
        await self._save_main(account.external_id, **changes)

    async def delete(self, account: Account) -> None:
        await self.http.request("DELETE", f"/api/v1/user/{account.external_id}", expect=(200, 204, 404))
