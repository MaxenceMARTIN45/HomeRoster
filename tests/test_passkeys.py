"""Fingerprint sign-in: a software authenticator (ES256 or RS256) registers a device, then signs in with it."""

from __future__ import annotations

import hashlib
import html
import json
import re
import secrets

import pyotp
import pytest
from fastapi.testclient import TestClient

from homeroster import db, passkeys
from homeroster.web.app import create_app
from test_web import _csrf, _setup

RP_ID = "testserver"
ORIGIN = "https://testserver"
PASSWORD = "Super-Secret-2026!"


# ---------------------------------------------------------------- a software authenticator


def cbor(value) -> bytes:
    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)
    if isinstance(value, bool):
        return bytes([0xF5 if value else 0xF4])
    if isinstance(value, int):
        return head(0, value) if value >= 0 else head(1, -1 - value)
    if isinstance(value, bytes):
        return head(2, len(value)) + value
    if isinstance(value, str):
        return head(3, len(value.encode())) + value.encode()
    if isinstance(value, list):
        return head(4, len(value)) + b"".join(cbor(v) for v in value)
    return head(5, len(value)) + b"".join(cbor(k) + cbor(v) for k, v in value.items())


def _der_int(n: int) -> bytes:
    raw = n.to_bytes((n.bit_length() + 8) // 8, "big")
    return b"\x02" + bytes([len(raw)]) + raw


def _is_prime(n: int) -> bool:
    if n % 2 == 0:
        return False
    d, r = n - 1, 0
    while d % 2 == 0:
        d, r = d // 2, r + 1
    for _ in range(20):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int) -> int:
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | 1
        if _is_prime(candidate):
            return candidate


class Authenticator:
    def __init__(self, alg: int = passkeys.ES256, rsa_bits: int = 1024):
        self.alg, self.count = alg, 0
        self.credential_id = secrets.token_bytes(16)
        if alg == passkeys.ES256:
            self.d = secrets.randbelow(passkeys._N - 1) + 1
            self.q = passkeys.ec_multiply(self.d, passkeys.G)
        else:
            self.e = 65537
            while True:
                p, q = _prime(rsa_bits // 2), _prime(rsa_bits // 2)
                if (p - 1) % self.e and (q - 1) % self.e and (p * q).bit_length() == rsa_bits:
                    break
            self.n, self.priv = p * q, pow(self.e, -1, (p - 1) * (q - 1))

    def cose(self) -> dict:
        if self.alg == passkeys.ES256:
            return {1: 2, 3: -7, -1: 1, -2: self.q[0].to_bytes(32, "big"), -3: self.q[1].to_bytes(32, "big")}
        return {1: 3, 3: -257, -1: self.n.to_bytes((self.n.bit_length() + 7) // 8, "big"), -2: self.e.to_bytes(3, "big")}

    def sign(self, message: bytes) -> bytes:
        digest = hashlib.sha256(message).digest()
        if self.alg == passkeys.ES256:
            e, n = int.from_bytes(digest, "big"), passkeys._N
            while True:
                k = secrets.randbelow(n - 1) + 1
                r = passkeys.ec_multiply(k, passkeys.G)[0] % n
                s = pow(k, -1, n) * (e + r * self.d) % n
                if r and s:
                    body = _der_int(r) + _der_int(s)
                    return b"\x30" + bytes([len(body)]) + body
        size = (self.n.bit_length() + 7) // 8
        tail = passkeys._SHA256_PREFIX + digest
        padded = b"\x00\x01" + b"\xff" * (size - len(tail) - 3) + b"\x00" + tail
        return pow(int.from_bytes(padded, "big"), self.priv, self.n).to_bytes(size, "big")

    def _auth_data(self, rp_id: str, flags: int, attested: bytes = b"") -> bytes:
        return hashlib.sha256(rp_id.encode()).digest() + bytes([flags]) + self.count.to_bytes(4, "big") + attested

    @staticmethod
    def _client(kind: str, challenge: str, origin: str) -> bytes:
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin}).encode()

    def create(self, options: dict, *, origin: str = ORIGIN) -> dict:
        attested = bytes(16) + len(self.credential_id).to_bytes(2, "big") + self.credential_id + cbor(self.cose())
        auth = self._auth_data(options["rpId"], 0x45, attested)
        return {"credential_id": passkeys.b64url(self.credential_id),
                "client_data": passkeys.b64url(self._client("webauthn.create", options["challenge"], origin)),
                "attestation_object": passkeys.b64url(cbor({"fmt": "none", "attStmt": {}, "authData": auth}))}

    def get(self, options: dict, *, origin: str = ORIGIN, flags: int = 0x05, count_step: int = 1) -> dict:
        self.count += count_step
        auth = self._auth_data(options["rpId"], flags)
        client = self._client("webauthn.get", options["challenge"], origin)
        return {"credential_id": passkeys.b64url(self.credential_id), "client_data": passkeys.b64url(client),
                "authenticator_data": passkeys.b64url(auth),
                "signature": passkeys.b64url(self.sign(auth + hashlib.sha256(client).digest()))}


# ---------------------------------------------------------------- helpers


def _options(page: str, attribute: str) -> dict:
    return json.loads(html.unescape(re.search(attribute + r"='([^']+)'", page).group(1)))


def _client(roster) -> TestClient:
    return TestClient(create_app(roster=roster, background_sync=False), base_url=ORIGIN,
                      headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36 Edg/140.0"})


def _password(client: TestClient) -> str:
    client.post("/logout", data={})
    r = client.post("/login", data={"username": "alex", "password": PASSWORD}, follow_redirects=False)
    return r.headers["location"]


def _code(client: TestClient, secret: str):
    db.run("UPDATE admin SET last_totp_step = 0")  # each code works once
    page = client.get("/login/code").text
    return client.post("/login/code", data={"code": pyotp.TOTP(secret).now(), "csrf": _csrf(page)}, follow_redirects=False)


def _register(client: TestClient, key: Authenticator):
    page = client.get("/passkey/offer").text
    return client.post("/passkey/register", data={"csrf": _csrf(page), **key.create(_options(page, "data-passkey-register"))},
                       follow_redirects=False)


# ---------------------------------------------------------------- tests


def test_signatures(monkeypatch):
    monkeypatch.setattr(passkeys, "MIN_RSA_BITS", 1024)
    for key in (Authenticator(), Authenticator(passkeys.RS256)):
        stored = passkeys.public_key_from_cose(passkeys.cbor_decode(cbor(key.cose()))[0])
        signature = key.sign(b"hello")
        assert passkeys.verify_signature(stored, b"hello", signature)
        assert not passkeys.verify_signature(stored, b"hellO", signature)
    monkeypatch.setattr(passkeys, "MIN_RSA_BITS", 2048)
    with pytest.raises(passkeys.PasskeyError):                       # weak RSA keys are refused
        passkeys.public_key_from_cose(Authenticator(passkeys.RS256).cose())


def test_known_device_signs_in_with_the_fingerprint(roster):
    key = Authenticator()
    with _client(roster) as client:
        secret = _setup(client)
        assert _password(client) == "/login/code"                    # new device: the 2FA code
        r = _code(client, secret)
        assert r.headers["location"] == "/passkey/offer"             # then the fingerprint is offered
        page = client.get("/passkey/offer").text
        options = _options(page, "data-passkey-register")
        assert options["rpId"] == RP_ID and options["exclude"] == [] and "Windows · Edge" in page
        r = _register(client, key)
        assert r.status_code == 303 and r.headers["location"].startswith("/people")
        assert client.cookies.get(passkeys.DEVICE_COOKIE)
        assert [p["name"] for p in passkeys.all_passkeys()] == ["Windows · Edge"]

        assert _password(client) == "/login/passkey"                 # known device: no code
        page = client.get("/login/passkey").text
        options = _options(page, "data-passkey-login")
        assert options["credential"] == passkeys.b64url(key.credential_id)
        answer = key.get(options)
        r = client.post("/login/passkey", data={"csrf": _csrf(page), **answer}, follow_redirects=False)
        assert r.headers["location"] == "/people"
        assert client.get("/people", follow_redirects=False).status_code == 200
        assert db.one("SELECT action FROM audit ORDER BY id DESC LIMIT 1")["action"] == "login_passkey"

        # The code is still accepted on a known device, and then nothing is offered again
        assert _password(client) == "/login/passkey"
        assert _code(client, secret).headers["location"] == "/people"


@pytest.mark.parametrize("attack", ["replay", "origin", "unverified", "counter", "signature"])
def test_bad_assertions_are_refused(roster, attack):
    key = Authenticator()
    with _client(roster) as client:
        secret = _setup(client)
        _password(client)
        _code(client, secret)
        _register(client, key)
        _password(client)
        page = client.get("/login/passkey").text
        options = _options(page, "data-passkey-login")
        if attack == "replay":                                        # a used challenge does not work twice
            answer = key.get(options)
            assert client.post("/login/passkey", data={"csrf": _csrf(page), **answer}, follow_redirects=False).status_code == 303
            _password(client)
            page = client.get("/login/passkey").text
        elif attack == "origin":
            answer = key.get(options, origin="https://evil.example")
        elif attack == "unverified":                                  # touched, but no fingerprint / PIN
            answer = key.get(options, flags=0x01)
        elif attack == "counter":                                     # cloned authenticator
            db.run("UPDATE passkeys SET sign_count = 50")
            answer = key.get(options)
        else:
            answer = key.get(options)
            answer["signature"] = passkeys.b64url(Authenticator().sign(b"other"))
        r = client.post("/login/passkey", data={"csrf": _csrf(page), **answer}, follow_redirects=False)
        assert r.status_code == 401
        assert client.get("/people", follow_redirects=False).headers["location"] == "/login"


def test_registration_needs_a_fresh_code_and_devices_can_be_removed(roster, monkeypatch):
    monkeypatch.setattr(passkeys, "MIN_RSA_BITS", 1024)
    key = Authenticator(passkeys.RS256)                             # Windows Hello often uses RSA keys
    with _client(roster) as client:
        secret = _setup(client)                                       # setup does not open the registration
        r = client.get("/passkey/offer", follow_redirects=False)
        assert r.headers["location"].startswith("/settings")
        page = client.get("/settings").text
        r = client.post("/settings/passkeys/add", data={"csrf": _csrf(page), "code": "000000"}, follow_redirects=False)
        assert r.headers["location"].startswith("/settings")          # wrong code
        db.run("UPDATE admin SET last_totp_step = 0")
        r = client.post("/settings/passkeys/add", data={"csrf": _csrf(page), "code": pyotp.TOTP(secret).now()},
                        follow_redirects=False)
        assert r.headers["location"] == "/passkey/offer"
        assert _register(client, key).headers["location"].startswith("/people")

        page = client.get("/settings").text
        assert "Windows · Edge" in page and "This device" in page
        pid = passkeys.all_passkeys()[0]["id"]
        client.post(f"/settings/passkeys/{pid}/delete", data={"csrf": _csrf(page)})
        assert passkeys.all_passkeys() == []
        assert _password(client) == "/login/code"                    # back to the 2FA code


def test_registration_checks_the_challenge_and_origin(roster):
    with _client(roster) as client:
        secret = _setup(client)
        _password(client)
        _code(client, secret)
        page = client.get("/passkey/offer").text
        options = _options(page, "data-passkey-register")
        forged = Authenticator().create({**options, "challenge": passkeys.b64url(b"x" * 32)})
        r = client.post("/passkey/register", data={"csrf": _csrf(page), **forged}, follow_redirects=False)
        assert r.headers["location"].startswith("/settings") and passkeys.all_passkeys() == []
        page = client.get("/passkey/offer").text
        options = _options(page, "data-passkey-register")
        forged = Authenticator().create(options, origin="https://testserver.evil.example")
        client.post("/passkey/register", data={"csrf": _csrf(page), **forged})
        assert passkeys.all_passkeys() == []
