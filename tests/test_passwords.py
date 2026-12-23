"""Generated passwords: strong for an attacker who knows the word lists, still easy to read out loud."""

from __future__ import annotations

import math
import re
from collections import Counter

import pytest

from homeroster import security as sec
from homeroster.i18n import languages
from test_web import _client

SHAPE = re.compile(r"([A-Z][a-z]{2,7}|[1-9]\d\d)(-([A-Z][a-z]{2,7}|[1-9]\d\d)){5}")


@pytest.mark.parametrize("path", sorted(sec.WORDS_DIR.glob("*.txt")), ids=lambda p: p.stem)
def test_the_word_lists_are_big_enough(path):
    words = path.read_text(encoding="ascii").split()
    assert len(words) == len(set(words)), "a repeated word would be likelier than the others"
    assert all(re.fullmatch(r"[a-z]{3,8}", w) for w in words)
    assert len(words) == 12000
    assert 4 * math.log2(len(words)) + 2 * math.log2(900) + math.log2(10) >= 77


def test_every_language_generates():
    for lang in languages():
        password = sec.generate_password(lang)
        assert SHAPE.fullmatch(password) and sum(part.isdigit() for part in password.split("-")) == 2
        assert sec.password_problem(password, sec.MIN_ADMIN_PASSWORD) is None
    assert sec.password_words("fr") != sec.password_words("en") == sec.password_words("ar")


def test_no_repetition_and_every_place_is_used():
    passwords = [sec.generate_password("fr").split("-") for _ in range(10000)]
    assert len({tuple(p) for p in passwords}) == 10000
    words = {part for p in passwords for part in p if not part.isdigit()}
    assert len(words) > 0.94 * len(sec.password_words("fr"))  # 40,000 draws out of 12,000 words: 96 % expected
    places = Counter(tuple(i for i, part in enumerate(p) if part.isdigit()) for p in passwords)
    assert len(places) == 10 and all(b - a > 1 for a, b in places), "two numbers side by side"
    assert all(800 < n < 1200 for n in places.values())


def test_the_words_are_in_the_language_of_the_person(roster):
    with _client(roster) as client:
        for lang in ("fr", "de"):
            words = {w.capitalize() for w in sec.password_words(lang)}
            for _ in range(5):
                parts = client.get(f"/password/new?lang={lang}").json()["password"].split("-")
                assert all(part in words for part in parts if not part.isdigit())
        assert client.get("/password/new?lang=../en").status_code == 200  # an unknown code: English


def test_the_wand_works_before_the_setup(roster):
    with _client(roster) as client:
        first, second = (client.get("/password/new") for _ in range(2))
        assert SHAPE.fullmatch(first.json()["password"]) and first.json() != second.json()
        assert first.headers["cache-control"] == "no-store"
