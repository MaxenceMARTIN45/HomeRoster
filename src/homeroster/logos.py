"""Logos embedded in the e-mails: the homelab's own logo and one per app.

A logo setting (``logo:`` of an app, ``homeroster.logo``) can be:

* ``builtin``: HomeRoster's own pictogram (``static/apps/<connector>.png``);
* an ``http(s)://`` URL: downloaded once, then cached in ``<data>/logos``;
* a file path (contains ``/`` or ends in .png / .jpg), e.g. ``/config/logo.png``;
* any other word: an icon name from the dashboard-icons collection (https://dashboard-icons.homarr.dev),
  such as ``nextcloud``. The built-in connectors default to their app's official icon from there.

The trademarks and logos belong to their owners; HomeRoster does not ship them, it only downloads them.
A logo that cannot be loaded falls back to the pictogram, so an e-mail never fails because of a logo.

E-mails link a logo by its public URL rather than attaching it (Gmail lists attached images as attachments):
the URL it was downloaded from, or the pictogram on the jsDelivr CDN. Only a local file, which has no
public URL, is attached.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from pathlib import Path

import httpx2

from .providers import base

log = logging.getLogger(__name__)

ICONS_URL = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/{name}.png"
#: HomeRoster's own pictograms (static/apps), as e-mails link them.
PICTOGRAM_URL = "https://cdn.jsdelivr.net/gh/MaxenceMARTIN45/HomeRoster@develop/src/homeroster/static/apps/{name}"
PICTOGRAMS_DIR = Path(__file__).resolve().parent / "static" / "apps"
MAX_BYTES = 1_000_000
SIGNATURES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpeg"}


def image_type(data: bytes) -> str | None:
    """``png`` or ``jpeg`` (what every mail client displays), else None."""
    return next((kind for magic, kind in SIGNATURES.items() if data.startswith(magic)), None)


def dimensions(data: bytes) -> tuple[int, int] | None:
    """Width and height of a PNG or JPEG, read from its header; None when they cannot be read."""
    kind = image_type(data)
    if kind == "png" and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if kind == "jpeg":
        i = 2
        while i + 9 < len(data) and data[i] == 0xFF:
            marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], "big")
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):   # start of frame
                return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
            i += 2 + length
    return None


def fit(data: bytes, box: int) -> tuple[int, int]:
    """The size to show the image at inside a ``box`` x ``box`` square, keeping its proportions."""
    size = dimensions(data)
    if not size or not all(size):
        return box, box
    width, height = size
    scale = box / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def source_of(setting: str) -> str:
    """Normalise a logo setting to ``builtin``, a URL or a path."""
    setting = setting.strip()
    if not setting or setting == "builtin" or setting.startswith(("http://", "https://")):
        return setting or "builtin"
    if "/" in setting or "\\" in setting or setting.lower().endswith((".png", ".jpg", ".jpeg")):
        return setting
    return ICONS_URL.format(name=setting.lower())


def _read(path: Path) -> bytes | None:
    """The file's bytes, None if it is missing or unreadable (blocking: run it in a thread)."""
    try:
        return path.read_bytes() if path.is_file() else None
    except OSError:
        return None


def _store(cached: Path, data: bytes) -> None:
    """Write the cache file atomically (blocking: run it in a thread)."""
    try:
        cached.parent.mkdir(parents=True, exist_ok=True)
        tmp = cached.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, cached)
    except OSError:
        pass  # a read-only data directory only costs a download per e-mail


async def _download(url: str, cache_dir: Path) -> bytes | None:
    cached = cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:24] + ".img")
    data = await asyncio.to_thread(_read, cached)
    if data is not None:
        return data
    try:
        async with httpx2.AsyncClient(timeout=base.TIMEOUT, transport=base.TRANSPORT, follow_redirects=True) as client:
            response = await client.get(url)
    except httpx2.HTTPError as e:
        log.info("logo %s not downloaded: %s", url, e.__class__.__name__)
        return None
    data = response.content if response.status_code == 200 else b""
    if not image_type(data) or len(data) > MAX_BYTES:
        log.info("logo %s ignored (HTTP %s, not a PNG/JPEG under 1 MB)", url, response.status_code)
        return None
    await asyncio.to_thread(_store, cached, data)
    return data


async def load(setting: str, *, cache_dir: Path, fallback: Path | None = None) -> bytes | None:
    """The logo's bytes (PNG or JPEG), else the fallback file, else None."""
    return (await resolve(setting, cache_dir=cache_dir, fallback=fallback))[0]


async def resolve(setting: str, *, cache_dir: Path, fallback: Path | None = None) -> tuple[bytes | None, str]:
    """The logo's bytes and the public URL an e-mail can link instead of attaching it ("" for a local file)."""
    source = source_of(setting)
    data: bytes | None = None
    if source.startswith(("http://", "https://")):
        data = await _download(source, cache_dir)
    elif source != "builtin":
        data = await asyncio.to_thread(_read, Path(source))
        if data is None:
            log.warning("logo file not readable: %s", source)
        elif not image_type(data) or len(data) > MAX_BYTES:
            log.warning("logo file ignored (not a PNG/JPEG under 1 MB): %s", source)
            data = None
    if data is not None:
        return data, source if source.startswith(("http://", "https://")) else ""
    data = await asyncio.to_thread(_read, fallback) if fallback is not None else None
    if data is None or fallback is None:
        return data, ""
    own = fallback.parent == PICTOGRAMS_DIR  # both resolved: STATIC_APPS_DIR of the connectors
    return data, PICTOGRAM_URL.format(name=fallback.name) if own else ""
