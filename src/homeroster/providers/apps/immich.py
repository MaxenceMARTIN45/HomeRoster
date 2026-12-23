"""Immich (v1.120+ / v2). Options: url, api_key.

The API key must belong to an admin and have the permissions
``adminUser.create``, ``adminUser.read``, ``adminUser.update`` and ``adminUser.delete``.
  POST /api/admin/users        {email, name, password, storageLabel, shouldChangePassword: false, notify: false}
  PUT  /api/admin/users/{id}   {password}
  DELETE /api/admin/users/{id} {force: true}      (no Immich trash: the photos are erased by a background job)
  POST /api/admin/users/{id}/restore              (only to start a failed deletion again, see below)
  GET  /api/admin/users[?withDeleted=true] · GET /api/server/version
People sign in to Immich with their e-mail address. It is also their storage label: with the storage template
enabled, their photos are stored in ``library/<e-mail>/`` instead of a folder named after their user id.
Disabling an account: impossible. Immich's admin API has no disabled or locked state (UserAdminUpdateDto:
email, password, pinCode, name, avatarColor, storageLabel, shouldChangePassword, quotaSizeInBytes, isAdmin);
its only other way is a soft delete, purged after the trash delay. HomeRoster never deletes to disable, so
``supports_disable`` is False: removing the access is the way to block someone.
Deleting: Immich answers at once, then a job erases the folders and, last, the user. When the job fails (a photo
still open on a FUSE or network disk: ``ENOTEMPTY``), Immich logs it, leaves the user "removing" with files on the
disk, and refuses another DELETE. ``delete`` therefore succeeds only once the user is gone from the list; a retry
restores the stuck user and deletes them again straight away, the only way to queue the job through the API.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any, ClassVar

from ..base import HttpService, ServiceError
from ..registry import register_app
from .base import Account, AppConnector, Person

ERASE_WAIT = 30.0    # seconds given to Immich to erase everything before reporting it as unfinished
ERASE_POLL = 1.0
ERASE_STALLED = 60.0  # a deletion asked for longer ago than this is started again


@register_app("immich")
class Immich(AppConnector):
    default_label = "Immich"
    default_description: ClassVar[dict[str, str]] = {"en": "Photos and videos", "fr": "Photos et vidéos"}
    default_color = "sky"
    default_icon = "photo"
    default_logo = "immich"
    default_data_kind = "photos"
    login_kind = "email"
    requires_email = True

    def __init__(self, app_id: str, options: dict[str, Any], *, domain: str):
        super().__init__(app_id, options, domain=domain)
        self.http = HttpService(self.label, str(options.get("url") or ""),
                                headers={"x-api-key": str(options.get("api_key") or "")})

    async def version(self) -> str:
        self.require("url", "api_key")
        v = await self.http.request("GET", "/api/server/version") or {}
        await self.http.request("GET", "/api/admin/users")  # make sure the key has admin rights
        version = f"{v.get('major')}.{v.get('minor')}.{v.get('patch')}"
        return version + (f"-{v['prerelease']}" if v.get("prerelease") is not None else "")

    async def find(self, person: Person, parent: Account | None = None) -> Account | None:
        if not person.email:
            return None
        self.require("url", "api_key")
        for user in await self.http.request("GET", "/api/admin/users") or []:
            if user.get("email", "").lower() == person.email.lower():
                return Account(user["id"], user["email"])
        return None

    async def accounts(self) -> list[Account] | None:
        self.require("url", "api_key")
        return [Account(u["id"], u.get("email", ""), u.get("email", ""))
                for u in await self.http.request("GET", "/api/admin/users") or []]

    async def create(self, person: Person, password: str | None, parent: Account | None = None) -> Account:
        if await self.find(person):
            raise ServiceError(self.label, "errors.account_exists", login=person.email)
        user = await self.http.request("POST", "/api/admin/users", expect=(200, 201), json={
            "email": person.email, "name": person.name, "password": password,
            "storageLabel": person.email.lower(),
            "shouldChangePassword": False, "notify": False})
        if not isinstance(user, dict) or not user.get("id"):
            raise ServiceError(self.label, "errors.missing_id")
        return Account(user["id"], person.email)

    async def set_password(self, account: Account, password: str) -> None:
        await self.http.request("PUT", f"/api/admin/users/{account.external_id}", json={"password": password})

    async def _any_state(self, user_id: str) -> dict[str, Any] | None:
        """The user, even deleted; None once Immich has erased their files and forgotten them."""
        users = await self.http.request("GET", "/api/admin/users", params={"withDeleted": "true"})
        if not isinstance(users, list):
            raise ServiceError(self.label, "errors.unexpected_response")
        return next((u for u in users if u.get("id") == user_id), None)

    async def delete(self, account: Account) -> None:
        path = f"/api/admin/users/{account.external_id}"
        user = await self._any_state(account.external_id)
        if user is None:
            return
        if not _being_erased(user):
            if user.get("deletedAt"):
                await self.http.request("POST", f"{path}/restore", expect=(200, 201, 204))
            await self.http.request("DELETE", path, json={"force": True}, expect=(200, 204))
        deadline = time.monotonic() + ERASE_WAIT
        while await self._any_state(account.external_id):
            if time.monotonic() >= deadline:
                raise ServiceError(self.label, "errors.still_erasing", app=self.label)
            await asyncio.sleep(ERASE_POLL)


def _being_erased(user: dict[str, Any]) -> bool:
    """A forced deletion asked for recently: its job is probably still running."""
    if user.get("status") != "removing" or not user.get("deletedAt"):
        return False
    asked = datetime.fromisoformat(str(user["deletedAt"]).replace("Z", "+00:00"))
    return time.time() - asked.timestamp() < ERASE_STALLED
