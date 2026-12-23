"""Generated passwords: strong for an attacker who knows the word lists, still easy to read out loud."""

from __future__ import annotations

import math
import re

import pytest

from homeroster import security as sec
from homeroster.i18n import languages
from test_web import _client

SHAPE = re.compile(r"([A-Z][a-z]{2,6}|[1-9]\d\d)(-([A-Z][a-z]{2,6}|[1-9]\d\d)){4}")


@pytest.mark.parametrize("path", sorted(sec.WORDS_DIR.glob("*.txt")), ids=lambda p: p.stem)
def test_the_word_lists_are_big_enough(path):
    words = path.read_text(encoding="ascii").split()
    assert len(words) == len(set(words)), "a repeated word would be likelier than the others"
    assert all(re.fullmatch(r"[a-z]{3,7}", w) for w in words)
    assert 4 * math.log2(len(words)) + math.log2(900 * 5) >= 55


def test_every_language_generates():
    for lang in languages():
        password = sec.generate_password(lang)
        assert SHAPE.fullmatch(password) and sum(part.isdigit() for part in password.split("-")) == 1
        assert sec.password_problem(password, sec.MIN_ADMIN_PASSWORD) is None
    assert sec.password_words("fr") != sec.password_words("en") == sec.password_words("ar")


def test_no_repetition_and_every_place_is_used():
    passwords = [sec.generate_password("fr") for _ in range(5000)]
    assert len(set(passwords)) == 5000
    words = {part for p in passwords for part in p.split("-") if not part.isdigit()}
    assert len(words) > 0.98 * len(sec.password_words("fr"))
    places = [next(i for i, part in enumerate(p.split("-")) if part.isdigit()) for p in passwords]
    assert all(800 < places.count(i) < 1200 for i in range(5))


def test_the_wand_works_before_the_setup(roster):
    with _client(roster) as client:
        first, second = (client.get("/password/new") for _ in range(2))
        assert SHAPE.fullmatch(first.json()["password"]) and first.json() != second.json()
        assert first.headers["cache-control"] == "no-store"
