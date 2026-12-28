"""The light markup of the announcements: a small subset of Markdown, turned into blocks an e-mail template can draw.

    ## Heading                      a section title
    ### 🎬 Title + text below       a card, with its emoji in a tile (a new feature, a tip...)
    > text                          a highlighted note
    - item  /  1. item              lists
    ---                             a separator
    [Label](https://...)            alone on its line: a button; inside a sentence: a link
    ![Description](https://...)     alone on its line: a picture (``image:<id>``: one added in the editor)
    **bold**  *italic*  `code`      inside any text

Everything else is a paragraph, and its line breaks are kept. The text is always escaped: no HTML goes through, and only
http(s) and mailto links do. To add a block: recognise it in ``parse``, draw it in ``templates/emails/_blocks.html`` and
write it in ``plain``.
"""

from __future__ import annotations

import re
from typing import Any

from markupsafe import Markup, escape

_WEB = r"https?://[^\s()<>]+(?:\([^\s()<>]*\)[^\s()<>]*)*"
_INLINE = re.compile(rf"`(?P<code>[^`]+)`|\[(?P<label>[^\]]+)\]\((?P<url>{_WEB}|mailto:[^\s()<>]+)\)|\*\*(?P<bold>.+?)\*\*"
                     rf"|\*(?P<italic>[^\s*](?:[^*]*[^\s*])?)\*|(?P<bare>{_WEB})")
_BUTTON = re.compile(rf"\[([^\]]+)\]\(({_WEB}|mailto:[^\s()<>]+)\)")
_IMAGE = re.compile(rf"!\[([^\]]*)\]\(({_WEB}|image:[0-9a-f]+)\)")
_HEADING = re.compile(r"(#{1,3})\s+(.+)")
_ITEM = re.compile(r"(?:[-*•]|(\d{1,3})[.)])\s+(.+)")
_RULE = re.compile(r"(?:-{3,}|\*{3,}|_{3,})")
_LEAD_EMOJI = re.compile(r"([^\w\s]+)\s+(.+)")

Block = dict[str, Any]


def inline(text: str) -> Markup:
    """Bold, italic, code and links of one piece of text, as safe HTML."""
    out, end = [], 0
    for m in _INLINE.finditer(text):
        out.append(escape(text[end:m.start()]))
        end = m.end()
        if m["code"]:
            out.append(Markup('<code class="soft" style="padding:1px 6px;border-radius:6px;background:#f6f7fb;'
                              'font-family:Consolas,Menlo,monospace;font-size:.92em;">{}</code>').format(m["code"]))
        elif m["bold"]:
            out.append(Markup("<strong>{}</strong>").format(inline(m["bold"])))
        elif m["italic"]:
            out.append(Markup("<em>{}</em>").format(inline(m["italic"])))
        else:
            url, tail = m["url"] or m["bare"], ""
            if m["bare"]:  # the full stop ending a sentence is not part of the address
                url = m["bare"].rstrip(".,;:!?'\"")
                tail = m["bare"][len(url):]
            out.append(Markup('<a href="{}" class="link" style="color:#5338e0;font-weight:600;">{}</a>{}').format(
                url, m["label"] or url, tail))
    out.append(escape(text[end:]))
    return Markup("").join(out)


def _lines(text: str) -> list[str]:
    return [line.strip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def _starts_block(line: str) -> bool:
    return bool(line.startswith(">") or any(p.fullmatch(line) for p in (_HEADING, _ITEM, _RULE, _BUTTON, _IMAGE)))


def parse(text: str) -> list[Block]:
    """The blocks of the text, in order: ``{"type": ..., ...}``. Their texts are still raw (see ``inline``)."""
    lines, blocks, i = _lines(text), [], 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line:
            continue
        if _RULE.fullmatch(line):
            blocks.append({"type": "rule"})
        elif m := _IMAGE.fullmatch(line):
            blocks.append({"type": "image", "alt": m[1], "url": m[2]})
        elif m := _BUTTON.fullmatch(line):
            blocks.append({"type": "button", "text": m[1], "url": m[2]})
        elif (m := _HEADING.fullmatch(line)) and len(m[1]) < 3:
            blocks.append({"type": "heading", "text": m[2]})
        elif m:  # a card: its title, then the lines below it up to the next empty one
            while i < len(lines) and not lines[i]:
                i += 1
            start = i
            while i < len(lines) and lines[i] and not _HEADING.fullmatch(lines[i]) and not _RULE.fullmatch(lines[i]):
                i += 1
            emoji = _LEAD_EMOJI.fullmatch(m[2])
            has_emoji = bool(emoji) and any(ord(c) > 0x2190 for c in emoji[1])
            blocks.append({"type": "card", "emoji": emoji[1] if has_emoji else "", "text": emoji[2] if has_emoji else m[2],
                           "blocks": parse("\n".join(lines[start:i]))})
        elif line.startswith(">"):
            note = [line[1:].strip()]
            while i < len(lines) and lines[i].startswith(">"):
                note.append(lines[i][1:].strip())
                i += 1
            blocks.append({"type": "note", "lines": note})
        elif m := _ITEM.fullmatch(line):
            ordered, last = bool(m[1]), blocks[-1] if blocks else {}
            if last.get("type") != "list" or last["ordered"] != ordered:
                last = {"type": "list", "ordered": ordered, "start": int(m[1] or 1), "items": []}
                blocks.append(last)
            item = [m[2]]
            while i < len(lines) and lines[i] and not _starts_block(lines[i]):  # an item written on several lines
                item.append(lines[i])
                i += 1
            last["items"].append(" ".join(item))
        else:
            paragraph = [line]
            while i < len(lines) and lines[i] and not _starts_block(lines[i]):
                paragraph.append(lines[i])
                i += 1
            blocks.append({"type": "text", "lines": paragraph})
    return blocks


def _plain_inline(text: str) -> str:
    def show(m: re.Match[str]) -> str:
        if m["url"]:
            return f"{m['label']} ({m['url'].removeprefix('mailto:')})"
        return m["bare"] or m["code"] or _plain_inline(m["bold"] or m["italic"])
    return _INLINE.sub(show, text)


def plain(blocks: list[Block]) -> str:
    """The same blocks for the text part of the e-mail."""
    out = []
    for b in blocks:
        kind = b["type"]
        if kind == "heading":
            out.append(_plain_inline(b["text"]).upper())
        elif kind == "card":
            title = f"{b['emoji']} {_plain_inline(b['text'])}".strip()
            out.append("\n".join(filter(None, [title, plain(b["blocks"])])))
        elif kind == "list":
            out.append("\n".join(f"{b['start'] + n}. {_plain_inline(item)}" if b["ordered"] else f"- {_plain_inline(item)}"
                                 for n, item in enumerate(b["items"])))
        elif kind == "button":
            out.append(f"{b['text']}: {b['url'].removeprefix('mailto:')}")
        elif kind == "image":
            address = "" if b["url"].startswith("image:") else b["url"]
            out.append(": ".join(filter(None, [b["alt"], address])))
        elif kind == "rule":
            out.append("-" * 30)
        else:
            out.append("\n".join(_plain_inline(line) for line in b["lines"]))
    return "\n\n".join(filter(None, out))


def images(blocks: list[Block]) -> list[Block]:
    """Every picture, those inside the cards included."""
    return [found for b in blocks for found in ([b] if b["type"] == "image" else images(b.get("blocks", [])))]
