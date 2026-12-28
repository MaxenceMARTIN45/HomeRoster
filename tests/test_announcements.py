"""Announcements: the markup, one e-mail per recipient, the choice of recipients, pictures, retries, drafts, templates."""

from __future__ import annotations

import asyncio
import sqlite3
import time

import pytest

from homeroster import db, markup
from homeroster.core import announcements as core
from homeroster.i18n import catalogs, current_language, set_language
from homeroster.providers.mail import smtp
from test_web import _client, _csrf, _setup

PNG = b"\x89PNG\r\n\x1a\n" + b"\0\0\0\rIHDR" + (300).to_bytes(4, "big") + (200).to_bytes(4, "big") + b"\x08\x06\0\0\0"


@pytest.fixture(autouse=True)
def _no_pause(monkeypatch):
    monkeypatch.setattr(core, "PAUSE", 0)


def _people() -> dict[str, int]:
    return {"alex": db.create_person("alex", "Alex", "alex@example.com", "en", True),
            "julia": db.create_person("julia", "Julia", "julia@example.com", "fr"),
            "sam": db.create_person("sam", "Sam", "sam@example.com", "en"),
            "zoe": db.create_person("zoe", "Zoé")}                                     # no address


def _form(client, **fields) -> dict:
    page = client.get("/announcements/new").text
    return {"csrf": _csrf(page), "token": page.split('name="token" value="')[1].split('"')[0], "kind": "news",
            "subject": "Collections", "body": "Hi {name}!", **fields}


def _wait(aid: int) -> None:
    for _ in range(200):
        if not core.is_sending(aid) and all(r["status"] != "pending" for r in db.announcement_recipients(aid)):
            return
        time.sleep(0.02)
    raise AssertionError("still sending")


def test_markup_blocks():
    blocks = markup.parse("Hello\nyou\n\n## News\n### 🎬 Collections\n\nAll the films\n- one\n- two\n\nAfter\n\n> note\n> more\n---\n"
                          "[Open](https://a.example/x)\n![Pic](image:0af1)\n3. three\n4. four")
    assert [b["type"] for b in blocks] == ["text", "heading", "card", "text", "note", "rule", "button", "image", "list"]
    assert blocks[0]["lines"] == ["Hello", "you"] and blocks[4]["lines"] == ["note", "more"]
    assert blocks[2]["emoji"] == "🎬" and [b["type"] for b in blocks[2]["blocks"]] == ["text", "list"]
    assert blocks[8]["ordered"] and blocks[8]["start"] == 3 and blocks[8]["items"] == ["three", "four"]
    assert "Open: https://a.example/x" in markup.plain(blocks) and "image:" not in markup.plain(blocks)


def test_markup_is_escaped_and_only_links_to_the_web():
    html = str(markup.inline('<img src=x> **a <b>** *i* `<c>` [x](javascript:alert) [y](https://e.example/"onclick=1) https://f.example/a_b.'))
    assert "<img" not in html and "<b>" not in html and "<c>" not in html and 'href="javascript' not in html
    assert '"onclick' not in html and "<strong>a &lt;b&gt;</strong>" in html and "<em>i</em>" in html
    assert 'href="https://f.example/a_b"' in html and html.endswith("</a>.")
    assert str(markup.inline("2 * 3 * 4")) == "2 * 3 * 4"


def test_each_person_gets_their_own_email(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        ids = _people()
        page = client.get("/announcements/new").text
        assert page.count(" checked ") == 3 and ' style="' not in page                 # everybody who has an address
        data = _form(client, people=[ids["alex"], ids["julia"], ids["zoe"]],            # Sam is left out
                     extra="Mia <mia@example.org>; JULIA@example.com, bob@example.org", subject="Hello\r\nBcc: x@example.com")
        r = client.post("/announcements", data=data, follow_redirects=False)
        aid = db.announcements()[0]["id"]
        assert r.headers["location"] == f"/announcements/{aid}?sent=1"
        _wait(aid)

        assert [m["To"] for m in homelab.mails] == ["alex@example.com", "julia@example.com", "mia@example.org", "bob@example.org"]
        addresses = [m["To"] for m in homelab.mails]
        for mail, name in zip(homelab.mails, ["Alex", "Julia", "Mia", "bob"], strict=True):
            assert mail["Cc"] is None and mail["Bcc"] is None and mail["Subject"] == "Hello Bcc: x@example.com"
            others = [a for a in addresses if a != mail["To"]]
            assert not any(other in mail.as_string() for other in others)               # nobody sees the others
            assert all(f"Hi {name}!" in mail.get_body((kind,)).get_content() for kind in ("html", "plain"))
        assert "Serveur" in homelab.mails[1]["From"] or "serveur" in homelab.mails[1]["From"].lower()   # her language
        assert len({m["Message-ID"] for m in homelab.mails}) == 4
        assert "4 of 4 sent" in client.get(f"/announcements/{aid}").text

        assert "already sent" in client.post("/announcements", data=data).text            # the same form, submitted twice
        assert len(homelab.mails) == 4
        assert "Hi {name}!" in client.get(f"/announcements/new?reuse={aid}").text
        client.post(f"/announcements/{aid}/delete", data={"csrf": data["csrf"]})
        assert not db.announcements() and not db.query("SELECT * FROM announcement_recipients")


def test_mistakes_keep_the_text(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        ids = _people()
        for fields, message in (({}, "at least one recipient"), ({"extra": "nope"}, "Not an e-mail address: nope"),
                                ({"people": [ids["sam"]], "subject": " "}, "Write a subject"),
                                ({"people": [ids["zoe"]]}, "at least one recipient")):
            r = client.post("/announcements", data=_form(client, **fields))
            assert r.status_code == 400 and message in r.text and "Hi {name}!" in r.text
        client.post("/announcements", data=_form(client, people=[ids["sam"]], csrf="forged"))
        assert not homelab.mails and not db.announcements()
        client.cookies.clear()
        for url in ("/announcements", "/announcements/new", "/announcements/preview", "/announcements/images/00"):
            assert client.get(url, follow_redirects=False).headers["location"] == "/login"


def test_one_failure_does_not_stop_the_others_and_is_retried(roster, homelab, monkeypatch):
    def sender(message):
        if message["To"] == "julia@example.com":
            raise OSError("mailbox")
        homelab.mails.append(message)
    monkeypatch.setattr(smtp, "SENDER", sender)
    with _client(roster) as client:
        _setup(client)
        ids = _people()
        client.post("/announcements", data=_form(client, people=[ids["alex"], ids["julia"], ids["sam"]]))
        aid = db.announcements()[0]["id"]
        _wait(aid)
        assert [m["To"] for m in homelab.mails] == ["alex@example.com", "sam@example.com"]
        page = client.get(f"/announcements/{aid}").text
        assert "2 of 3 sent" in page and "could not send: OSError" in page
        monkeypatch.setattr(smtp, "SENDER", homelab.mails.append)
        client.post(f"/announcements/{aid}/retry", data={"csrf": _csrf(page)})
        for _ in range(200):
            if db.announcements()[0]["sent"] == 3:
                break
            time.sleep(0.02)
        assert [m["To"] for m in homelab.mails][2:] == ["julia@example.com"]              # only the one left


def test_pictures_preview_and_test_email(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        data = _form(client)
        csrf = {"csrf": data["csrf"]}
        assert client.post("/announcements/images", data=csrf, files={"file": ("a.svg", b"<svg/>")}).status_code == 400
        image = client.post("/announcements/images", data=csrf, files={"file": ("a.png", PNG)}).json()["id"]
        data["body"] = f"### 🎬 New\nText\n![Collections](image:{image})\n\n![gone](image:beef)"

        r = client.post("/announcements/preview", data=data)
        assert f'src="/announcements/images/{image}"' in r.text and "cid:" not in r.text and 'alt="gone"' not in r.text
        for response in (r, client.get("/announcements/preview")):
            assert "default-src 'none'" in response.headers["content-security-policy"]
            assert response.headers["x-frame-options"] == "SAMEORIGIN"
        assert client.get("/announcements").headers["x-frame-options"] == "DENY"
        assert client.get(f"/announcements/images/{image}").content == PNG

        answer = client.post("/announcements/test", data=data).json()
        [mail] = homelab.mails
        assert answer["ok"] and mail["To"] == roster.mail.admin_address and not db.announcements()
        [picture] = [p for p in mail.walk() if p.get_content_maintype() == "image"]
        assert picture.get_content() == PNG and picture["Content-ID"] == f"<img-{image}>"
        html = mail.get_body(("html",)).get_content()
        assert f'src="cid:img-{image}"' in html and 'width="300"' in html


def test_a_draft_is_kept_then_sent_once(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        ids = _people()
        data = _form(client, subject="", people=[ids["sam"]], extra="not finished")
        assert "Write something first" in client.post("/announcements/drafts", data={**data, "body": " "}).text
        r = client.post("/announcements/drafts", data=data, follow_redirects=False)              # nothing is checked yet
        [draft] = db.drafts()
        assert r.headers["location"].startswith(f"/announcements/drafts/{draft['id']}?saved=1&") and not homelab.mails
        assert "(no subject)" in client.get("/announcements").text

        page = client.get(f"/announcements/drafts/{draft['id']}").text
        assert "Hi {name}!" in page and "not finished" in page and data["token"] in page and "data-saved" in page
        assert page.count(" checked ") == 1
        data.update(subject="Ready", extra="", people=[ids[n] for n in ("alex", "julia", "sam")])
        r = client.post("/announcements/drafts", data=data, follow_redirects=False)              # the same one, updated
        assert "saved=1" not in r.headers["location"] and len(db.drafts()) == 1
        db.create_person("mia", "Mia", "mia@example.com", "en")                                  # "everybody" includes her
        assert client.get(f"/announcements/drafts/{draft['id']}").text.count(" checked ") == 4

        failed = client.post("/announcements", data={**data, "people": []})                      # a mistake keeps the draft
        assert failed.status_code == 400 and data["token"] in failed.text and len(db.drafts()) == 1
        r = client.post("/announcements", data=data, follow_redirects=False)
        aid = db.announcements()[0]["id"]
        assert r.headers["location"] == f"/announcements/{aid}" and not db.drafts()
        _wait(aid)
        assert "already sent" in client.post("/announcements", data=data).text and len(homelab.mails) == 3

        client.post("/announcements/drafts", data=data)                                          # back to the old tab: a new draft
        [draft] = db.drafts()
        assert draft["token"] != data["token"]
        client.post(f"/announcements/drafts/{draft['id']}/delete", data={"csrf": "forged"})
        assert db.drafts()
        client.post(f"/announcements/drafts/{draft['id']}/delete", data={"csrf": data["csrf"]})
        assert not db.drafts() and "does not exist" in client.get(f"/announcements/drafts/{draft['id']}").text


def test_builtin_templates_in_every_language(roster):
    media = next(a for a in roster.apps.values() if a.data_kind == "media")
    before = current_language()
    try:
        for language in catalogs():
            set_language(language)
            for template_id, template in core.TEMPLATES.items():
                message = core.from_template(roster, template_id)
                assert message["subject"] and message["kind"] in core.KINDS and "{name}" in message["body"]
                types = {b["type"] for b in markup.parse(message["body"])}
                assert ("button" in types) == (media.public_url in message["body"]) == template.media_button
                assert types & {"card", "note"}, (language, template_id)
    finally:
        set_language(before)


def test_own_templates(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        _people()
        page = client.get("/announcements").text
        assert "New films of the week" in page and ' style="' not in page
        page = client.get("/announcements/new?template=films_week").text
        assert "Film title (year)" in page and "data-fresh" not in page and page.count(" checked ") == 3
        for unknown in ("nope", "99", "9" * 30, "²"):
            assert "does not exist" in client.get("/announcements/new", params={"template": unknown}).text

        data = _form(client, subject="Friday films")
        assert client.post("/announcements/templates", data={**data, "body": ""}).json()["ok"] is False
        assert client.post("/announcements/templates", data={**data, "name": " <b>Mine</b> "}).json()["ok"]
        [mine] = db.templates()
        assert mine["name"] == "<b>Mine</b>" and "&lt;b&gt;Mine" in client.get("/announcements").text
        url = f"/announcements/templates/{mine['id']}"
        page = client.get(url).text
        assert 'name="people"' not in page and 'name="extra"' not in page and "data-confirm" not in page
        assert client.post(url, data={**data, "name": "Kept", "body": ""}).status_code == 400
        client.post(url, data={**data, "name": "Films", "body": "Hello {name}"})
        assert "Hello {name}" in client.get(f"/announcements/new?template={mine['id']}").text
        client.post(f"{url}/delete", data={"csrf": data["csrf"]})
        assert not db.templates() and not homelab.mails


def test_pictures_of_drafts_and_templates_are_kept(roster):
    ids = [db.add_image(PNG + bytes([n])) for n in range(4)]
    db.save_draft("t", "news", "", f"![a](image:{ids[0]})", "", None)
    db.add_template("t", "news", "", f"![a](image:{ids[1]})")
    db.run("UPDATE announcement_images SET added_at = 0")
    db.add_image(PNG)
    assert [db.image(i) is not None for i in ids] == [True, True, False, False]


def _schedule(client, data: dict, delay: float, **fields):
    return client.post("/announcements/schedule", data={**data, "send_at": int(time.time() + delay), **fields}, follow_redirects=False)


def test_recipients_can_be_picked_by_language(roster):
    with _client(roster) as client:
        _setup(client)
        db.create_person("alex", "Alex", "alex@example.com", "en")
        assert "data-pick-language" not in client.get("/announcements/new").text                 # one language: nothing to pick
        db.create_person("kenji", "Kenji", "", "zh")
        db.create_person("julia", "Julia", "julia@example.com", "fr")
        page = client.get("/announcements/new").text
        assert page.count("data-pick-language=") == 2 and 'data-pick-language="fr"' in page and 'data-language="fr"' in page


def test_a_scheduled_message_is_sent_at_its_time(roster, homelab, monkeypatch):
    with _client(roster) as client:
        _setup(client)
        ids = _people()
        data = _form(client, people=[ids["julia"], ids["sam"]], extra="mia@example.org")
        for delay, fields in ((-60, {}), (400 * 86400, {}), (60, {"send_at": ""}), (60, {"send_at": "nan"}), (60, {"send_at": "9" * 40})):
            r = _schedule(client, data, delay, **fields)
            assert r.status_code == 400 and "in the coming year" in r.text and "Hi {name}!" in r.text
        assert "Write a subject" in _schedule(client, data, 60, subject="").text
        assert "at least one recipient" in _schedule(client, data, 60, people=[], extra="").text and not db.drafts()

        assert _schedule(client, data, 3000).headers["location"].startswith("/announcements?saved=1&")
        [draft] = db.drafts()
        page = client.get("/announcements").text
        assert 'id="scheduled"' in page and 'id="drafts"' not in page
        assert "Cancel the scheduled sending" in client.get(f"/announcements/drafts/{draft['id']}").text
        asyncio.run(core.send_scheduled(roster))
        assert not homelab.mails                                                                    # too early

        db.delete_person(ids["sam"], [], 0)                                                         # gone meanwhile
        now = time.time()
        with monkeypatch.context() as later:
            later.setattr(core.time, "time", lambda: now + 3010)
            asyncio.run(core.send_scheduled(roster))
            asyncio.run(core.send_scheduled(roster))
        assert [m["To"] for m in homelab.mails] == ["julia@example.com", "mia@example.org"] and not db.drafts()
        assert "2 of 2 sent" in client.get(f"/announcements/{db.announcements()[0]['id']}").text
        assert "already+sent" in _schedule(client, data, 60).headers["location"].replace("%20", "+") and not db.drafts()


def test_a_scheduled_message_can_be_cancelled(roster, homelab):
    with _client(roster) as client:
        _setup(client)
        data = _form(client, people=[_people()["sam"]])
        _schedule(client, data, 60)
        r = client.post("/announcements/drafts", data=data, follow_redirects=False)
        assert "cancelled" in r.headers["location"] and db.drafts()[0]["scheduled_at"] == 0
        assert db.due_draft(time.time() + 100) is None


def test_a_scheduled_message_that_cannot_be_sent(roster, homelab, monkeypatch):
    with _client(roster) as client:
        _setup(client)
        sam = _people()["sam"]
        admin = roster.mail.admin_address
        base = ("news", "Maintenance", "Tonight", "", {sam})
        db.save_draft("late", *base, time.time() - core.LATE - 60)                                   # HomeRoster was off
        asyncio.run(core.send_scheduled(roster))
        assert [m["To"] for m in homelab.mails] == [admin] and "was not sent" in homelab.mails[0]["Subject"]
        [draft] = db.drafts()
        assert draft["missed_at"] and not draft["scheduled_at"] and not db.announcements()
        assert "Not sent at the scheduled time" in client.get("/announcements").text
        assert "Not sent at the scheduled time" in client.get(f"/announcements/drafts/{draft['id']}").text
        asyncio.run(core.send_scheduled(roster))
        assert len(homelab.mails) == 1                                                               # told once
        db.delete_draft(draft["id"])

        db.save_draft("nobody", "news", "Hello", "Hi", "", {9999}, time.time() - 5)
        asyncio.run(core.send_scheduled(roster))
        assert db.drafts()[0]["missed_at"] and not db.announcements()

        def sender(message):
            if message["To"] == "sam@example.com":
                raise OSError("mailbox")
            homelab.mails.append(message)
        monkeypatch.setattr(smtp, "SENDER", sender)
        db.save_draft("fails", *base, time.time() - 5)
        asyncio.run(core.send_scheduled(roster))
        assert "did not reach everybody" in homelab.mails[-1]["Subject"] and db.announcements()[0]["sent"] == 0


def test_drafts_saved_before_scheduling_existed_are_kept(tmp_path):
    path = str(tmp_path / "old.db")
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE announcement_drafts (id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, "
                "subject TEXT NOT NULL, body TEXT NOT NULL, extra TEXT NOT NULL, people TEXT NOT NULL, updated_at REAL NOT NULL)")
    old.execute("INSERT INTO announcement_drafts VALUES(1, 't', 'news', 'Old', 'Hi', '', 'null', 1)")
    old.commit()
    old.close()
    db.connect(path)
    try:
        assert db.drafts()[0]["subject"] == "Old" and db.due_draft(time.time()) is None
    finally:
        db.connect(":memory:")
