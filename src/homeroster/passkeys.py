"""Fingerprint sign-in (WebAuthn passkeys) on the devices the admin has already confirmed with a 2FA code.

A device is recognized by a long-lived cookie (``homeroster_device``) tied to a passkey created on it: Windows Hello
(fingerprint, face or PIN), the Android screen lock (fingerprint), Touch ID. Once a device is known, signing in asks
for the password and then the fingerprint instead of the 6-digit code. An unknown device still asks for the code and
then offers to register the fingerprint.

Only the verification side of WebAuthn is needed, so it is done here in pure Python (no new dependency): a small CBOR
decoder, ES256 (ECDSA P-256) and RS256 (RSA PKCS#1 v1.5) signature checks on public data, attestation ``none``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass

from fastapi import Request

from . import db

DEVICE_COOKIE = "homeroster_device"
DEVICE_COOKIE_AGE = 400 * 24 * 3600   # the longest a browser keeps a cookie
#: A device can be registered for this long after the 2FA code was typed in the same session.
REGISTER_WINDOW = 10 * 60
MIN_RSA_BITS = 2048
USER_HANDLE = b"homeroster-admin"     # one admin account

FLAG_UP, FLAG_UV, FLAG_AT = 0x01, 0x04, 0x40
ES256, RS256 = -7, -257


class PasskeyError(Exception):
    """The browser's answer does not prove what it should. The message is for the logs, not for the screen."""


# ---------------------------------------------------------------- encoding


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    text = (text or "").strip()
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (ValueError, TypeError) as e:
        raise PasskeyError("invalid base64url") from e


def cbor_decode(data: bytes, pos: int = 0):
    """Decode one CBOR item at ``pos``: returns ``(value, next position)``. Enough for WebAuthn (no floats, no tags)."""
    if pos >= len(data):
        raise PasskeyError("truncated CBOR")
    first = data[pos]
    major, info = first >> 5, first & 0x1F
    pos += 1
    if info < 24:
        arg = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if pos + size > len(data):
            raise PasskeyError("truncated CBOR")
        arg = int.from_bytes(data[pos:pos + size], "big")
        pos += size
    else:
        raise PasskeyError("unsupported CBOR item")
    if major == 0:
        return arg, pos
    if major == 1:
        return -1 - arg, pos
    if major in (2, 3):
        if pos + arg > len(data):
            raise PasskeyError("truncated CBOR")
        raw = data[pos:pos + arg]
        return (raw if major == 2 else raw.decode()), pos + arg
    if major == 4:
        items = []
        for _ in range(arg):
            item, pos = cbor_decode(data, pos)
            items.append(item)
        return items, pos
    if major == 5:
        result = {}
        for _ in range(arg):
            key, pos = cbor_decode(data, pos)
            result[key], pos = cbor_decode(data, pos)
        return result, pos
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], pos
    raise PasskeyError("unsupported CBOR item")


# ---------------------------------------------------------------- signatures (public data only: no timing concern)

# NIST P-256
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def _on_curve(point) -> bool:
    x, y = point
    return 0 <= x < _P and 0 <= y < _P and (y * y - (x * x * x + _A * x + _B)) % _P == 0


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    (x1, y1), (x2, y2) = p1, p2
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        slope = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        slope = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (slope * slope - x1 - x2) % _P
    return x3, (slope * (x1 - x3) - y1) % _P


def ec_multiply(k: int, point):
    result = None
    while k:
        if k & 1:
            result = _add(result, point)
        point = _add(point, point)
        k >>= 1
    return result


def _der_ints(sig: bytes) -> tuple[int, int]:
    """r and s of a DER ``SEQUENCE { INTEGER r, INTEGER s }``."""
    def length(pos: int) -> tuple[int, int]:
        first = sig[pos]
        if first < 0x80:
            return first, pos + 1
        size = first & 0x7F
        return int.from_bytes(sig[pos + 1:pos + 1 + size], "big"), pos + 1 + size
    try:
        if sig[0] != 0x30:
            raise PasskeyError("bad DER signature")
        _, pos = length(1)
        values = []
        for _ in range(2):
            if sig[pos] != 0x02:
                raise PasskeyError("bad DER signature")
            size, pos = length(pos + 1)
            values.append(int.from_bytes(sig[pos:pos + size], "big"))
            pos += size
    except IndexError as e:
        raise PasskeyError("bad DER signature") from e
    return values[0], values[1]


def verify_es256(x: int, y: int, message: bytes, signature: bytes) -> bool:
    if not _on_curve((x, y)):
        return False
    r, s = _der_ints(signature)
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    e = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    point = _add(ec_multiply(e * w % _N, G), ec_multiply(r * w % _N, (x, y)))
    return point is not None and point[0] % _N == r


_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def verify_rs256(n: int, e: int, message: bytes, signature: bytes) -> bool:
    if n.bit_length() < MIN_RSA_BITS or e < 3:
        return False
    size = (n.bit_length() + 7) // 8
    if len(signature) != size or int.from_bytes(signature, "big") >= n:
        return False
    decoded = pow(int.from_bytes(signature, "big"), e, n).to_bytes(size, "big")
    tail = _SHA256_PREFIX + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (size - len(tail) - 3) + b"\x00" + tail
    return hmac.compare_digest(decoded, expected)


def public_key_from_cose(cose: dict) -> dict:
    """The stored form of a COSE public key: ``{"alg": -7, "x": hex, "y": hex}`` or ``{"alg": -257, "n": hex, "e": int}``."""
    alg = cose.get(3)
    if alg == ES256 and cose.get(1) == 2 and cose.get(-1) == 1:
        x, y = cose.get(-2), cose.get(-3)
        if not (isinstance(x, bytes) and isinstance(y, bytes) and len(x) == 32 and len(y) == 32):
            raise PasskeyError("bad EC2 key")
        if not _on_curve((int.from_bytes(x, "big"), int.from_bytes(y, "big"))):
            raise PasskeyError("EC2 key not on P-256")
        return {"alg": ES256, "x": x.hex(), "y": y.hex()}
    if alg == RS256 and cose.get(1) == 3:
        n, e = cose.get(-1), cose.get(-2)
        if not (isinstance(n, bytes) and isinstance(e, bytes)) or int.from_bytes(n, "big").bit_length() < MIN_RSA_BITS:
            raise PasskeyError("bad RSA key")
        return {"alg": RS256, "n": n.hex(), "e": int.from_bytes(e, "big")}
    raise PasskeyError(f"unsupported key algorithm {alg}")


def verify_signature(key: dict, message: bytes, signature: bytes) -> bool:
    if key["alg"] == ES256:
        return verify_es256(int(key["x"], 16), int(key["y"], 16), message, signature)
    if key["alg"] == RS256:
        return verify_rs256(int(key["n"], 16), key["e"], message, signature)
    return False


# ---------------------------------------------------------------- WebAuthn ceremonies


def relying_party(request: Request) -> str:
    """The RP ID is the host name the admin opened HomeRoster with (the reverse proxy forwards ``Host``)."""
    return (request.url.hostname or "").lower()


def _check_client_data(raw: bytes, kind: str, challenge: str, rp_id: str) -> None:
    try:
        client = json.loads(raw)
    except ValueError as e:
        raise PasskeyError("clientDataJSON is not JSON") from e
    if client.get("type") != kind:
        raise PasskeyError(f"wrong ceremony {client.get('type')!r}")
    if not challenge or not hmac.compare_digest(str(client.get("challenge", "")), challenge):
        raise PasskeyError("wrong challenge")
    match = re.fullmatch(r"(https?)://([^/:]+)(:\d+)?", str(client.get("origin", "")))
    if not match or match.group(2).lower() != rp_id:
        raise PasskeyError(f"wrong origin {client.get('origin')!r}")
    if match.group(1) != "https" and rp_id != "localhost":
        raise PasskeyError("insecure origin")


def _parse_auth_data(auth: bytes, rp_id: str) -> tuple[int, int]:
    """Check the RP ID hash and the flags (user present and verified). Returns ``(flags, sign count)``."""
    if len(auth) < 37:
        raise PasskeyError("authenticatorData too short")
    if not hmac.compare_digest(auth[:32], hashlib.sha256(rp_id.encode()).digest()):
        raise PasskeyError("wrong RP ID hash")
    flags = auth[32]
    if not flags & FLAG_UP or not flags & FLAG_UV:
        raise PasskeyError("user not verified")
    return flags, int.from_bytes(auth[33:37], "big")


@dataclass
class NewPasskey:
    credential_id: str
    public_key: dict
    sign_count: int


def verify_registration(*, client_data: str, attestation_object: str, credential_id: str,
                        challenge: str, rp_id: str) -> NewPasskey:
    """Check the answer to ``navigator.credentials.create`` (attestation ``none``: the key itself is trusted)."""
    _check_client_data(unb64url(client_data), "webauthn.create", challenge, rp_id)
    attestation, _ = cbor_decode(unb64url(attestation_object))
    if not isinstance(attestation, dict) or not isinstance(attestation.get("authData"), bytes):
        raise PasskeyError("bad attestationObject")
    auth = attestation["authData"]
    flags, sign_count = _parse_auth_data(auth, rp_id)
    if not flags & FLAG_AT or len(auth) < 55:
        raise PasskeyError("no attested credential")
    size = int.from_bytes(auth[53:55], "big")
    raw_id = auth[55:55 + size]
    if len(raw_id) != size or b64url(raw_id) != credential_id.strip():
        raise PasskeyError("credential id mismatch")
    cose, _ = cbor_decode(auth, 55 + size)
    if not isinstance(cose, dict):
        raise PasskeyError("bad credential public key")
    return NewPasskey(b64url(raw_id), public_key_from_cose(cose), sign_count)


def verify_assertion(passkey, *, client_data: str, authenticator_data: str, signature: str,
                     challenge: str, rp_id: str) -> int:
    """Check the answer to ``navigator.credentials.get`` for a stored passkey. Returns the new sign count."""
    raw_client = unb64url(client_data)
    _check_client_data(raw_client, "webauthn.get", challenge, rp_id)
    auth = unb64url(authenticator_data)
    _, sign_count = _parse_auth_data(auth, rp_id)
    message = auth + hashlib.sha256(raw_client).digest()
    if not verify_signature(json.loads(passkey["public_key"]), message, unb64url(signature)):
        raise PasskeyError("bad signature")
    stored = passkey["sign_count"]
    if (sign_count or stored) and sign_count <= stored:   # a cloned authenticator replays an old counter
        raise PasskeyError("sign count went backwards")
    return sign_count


# ---------------------------------------------------------------- storage


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def all_passkeys() -> list:
    return db.query("SELECT * FROM passkeys ORDER BY created_at")


def for_device(request: Request) -> dict | None:
    """The passkey created on this device for this host name, if any."""
    token = request.cookies.get(DEVICE_COOKIE)
    if not token:
        return None
    row = db.one("SELECT * FROM passkeys WHERE device_hash = ? AND rp_id = ?", (_hash(token), relying_party(request)))
    return dict(row) if row else None


def save(new: NewPasskey, rp_id: str, name: str) -> str:
    """Store a passkey and return the device token to put in the cookie."""
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.run("INSERT INTO passkeys(credential_id, public_key, sign_count, rp_id, device_hash, name, created_at, last_used) "
           "VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
           (new.credential_id, json.dumps(new.public_key), new.sign_count, rp_id, _hash(token), name[:60], now, now))
    return token


def mark_used(passkey_id: int, sign_count: int) -> None:
    db.run("UPDATE passkeys SET sign_count = ?, last_used = ? WHERE id = ?", (sign_count, time.time(), passkey_id))


def delete(passkey_id: int) -> str | None:
    row = db.one("SELECT name FROM passkeys WHERE id = ?", (passkey_id,))
    db.run("DELETE FROM passkeys WHERE id = ?", (passkey_id,))
    return row["name"] if row else None


def new_challenge(session: dict) -> str:
    """A fresh challenge, kept in the session row until it is used once."""
    challenge = b64url(secrets.token_bytes(32))
    db.run("UPDATE sessions SET challenge = ? WHERE token_hash = ?", (challenge, session["token_hash"]))
    return challenge


def take_challenge(session: dict) -> str:
    db.run("UPDATE sessions SET challenge = '' WHERE token_hash = ?", (session["token_hash"],))
    return session.get("challenge") or ""


def code_is_fresh(session: dict) -> bool:
    return time.time() - (session.get("code_at") or 0) < REGISTER_WINDOW


def device_name(user_agent: str) -> str:
    """"Windows · Edge", "Android · Chrome"…: enough to tell the devices apart in Settings."""
    ua = user_agent or ""
    system = next((name for key, name in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"),
                                          ("Windows", "Windows"), ("Mac OS X", "Mac"), ("CrOS", "ChromeOS"),
                                          ("Linux", "Linux")) if key in ua), "")
    browser = next((name for key, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                                           ("Firefox/", "Firefox"), ("Chrome/", "Chrome"), ("Safari/", "Safari"))
                    if key in ua), "")
    return " · ".join(part for part in (system, browser) if part) or "?"
