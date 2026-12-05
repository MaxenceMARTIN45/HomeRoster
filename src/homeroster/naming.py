"""Naming convention linking VPN devices to people.

Every device is named ``"<person> - <device>"`` where ``<person>`` is the person's slug:
    "Alice"       -> "alice"        -> device "alice - phone"
    "Jean-Luc"    -> "jean_luc"     -> device "jean_luc - laptop"
    "Zoé Durand"  -> "zoe_durand"
This is what lets HomeRoster give a device the rights of its owner, even when the device was created by
hand in the VPN dashboard.
"""

from __future__ import annotations

import re
import unicodedata

SLUG_RE = re.compile(r"^[a-z0-9_]{1,32}$")
DEVICE_RE = re.compile(r"^[a-z0-9_]{1,24}$")
DEVICE_NAME_RE = re.compile(r"^\s*([a-z0-9_]+)\s+-\s+(.+?)\s*$")
#: A device whose name (after "<person> - ") starts with "tv": "tv", "tv salon", "tv-bedroom", "tv_2".
TV_RE = re.compile(r"^tv(?:$|[\s_-])", re.IGNORECASE)


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    return re.sub(r"_+", "_", text)[:32]


def person_slug(first_name: str, last_name: str, taken) -> str:
    """The login of a new person: "julia_martin", then "julia_martin_2", "julia_martin_3"... when taken.
    ``taken(slug)`` says whether a slug is already used. The first one is never numbered."""
    base = slugify(f"{first_name} {last_name}")
    if not base or not taken(base):
        return base
    n = 2
    while taken(f"{base[:32 - len(str(n)) - 1]}_{n}"):
        n += 1
    return f"{base[:32 - len(str(n)) - 1]}_{n}"


def device_slug(text: str) -> str:
    return slugify(text)[:24]


def device_name(person_slug: str, device: str) -> str:
    return f"{person_slug} - {device}"


def is_tv(device: str) -> bool:
    """A TV only ever opens the TV apps (``homeroster.tv_apps``, Jellyfin by default), whoever owns it."""
    return bool(TV_RE.match((device or "").strip()))


def parse_device_name(name: str) -> tuple[str, str] | None:
    """``"alice - laptop"`` -> ``("alice", "laptop")``; ``None`` when the name does not follow the convention."""
    match = DEVICE_NAME_RE.fullmatch(name or "")
    return (match.group(1), match.group(2)) if match else None
