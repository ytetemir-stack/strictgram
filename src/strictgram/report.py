"""Renders what happened in the chats as a single HTML page."""

from __future__ import annotations

import base64
import time
from html import escape
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from . import media
from .state import Event

if TYPE_CHECKING:
    from .fake import FakeTelegram

_TAGS = {
    "bold": "b",
    "italic": "i",
    "underline": "u",
    "strikethrough": "s",
    "code": "code",
    "pre": "code",
    "spoiler": "mark",
    "blockquote": "q",
    "expandable_blockquote": "q",
}

_STYLE = """
:root{--page:#e6ebee;--card:#fff;--text:#0f1419;--muted:#6b7a86;--user:#e3f6d3;--link:#1c78c0;
--button:#d7e3ec;--bad:#b3261e;--bad-bg:#fdeceb;--code:#eef2f5}
@media(prefers-color-scheme:dark){:root{--page:#0e1621;--card:#182533;--text:#f1f5f8;
--muted:#8da0b0;--user:#2b5278;--link:#6ab7ff;--button:#22364a;--bad:#ffb4ab;--bad-bg:#3b1f22;
--code:#101b27}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--text);font:15px/1.4 system-ui,sans-serif}
main{max-width:720px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 12px}
.meta,time{color:var(--muted);font-size:12px}
.row{display:flex;margin:6px 0}.row.user{justify-content:flex-end}
.bubble{max-width:80%;background:var(--card);border-radius:14px;padding:8px 12px;
overflow-wrap:anywhere}
.user .bubble{background:var(--user)}
.text{white-space:pre-wrap}
.bubble img{display:block;max-width:100%;max-height:260px;min-width:48px;border-radius:8px;
margin-bottom:6px}
.file{font-weight:600}.gone .bubble{opacity:.55;text-decoration:line-through}
.keys{display:grid;gap:4px;margin-top:8px}.keys div{display:flex;gap:4px}
.keys span{flex:1;text-align:center;background:var(--button);border-radius:8px;padding:5px 8px;
font-size:14px}
.note{margin:6px auto;text-align:center;color:var(--muted);font-size:13px}
.error{margin:8px 0;padding:10px 12px;border-radius:10px;background:var(--bad-bg);
border:1px solid var(--bad)}
.error b{color:var(--bad)}.error pre{margin:6px 0 0;white-space:pre-wrap;font-size:12px}
code{background:var(--code);border-radius:4px;padding:0 3px}a{color:var(--link)}
q{display:block;border-left:3px solid var(--link);padding-left:8px;quotes:none}
"""


def _formatted(text: str, entities: list[dict[str, Any]]) -> str:
    """Turn text with entities into HTML. Offsets are in UTF-16 units."""
    data = text.encode("utf-16-le")
    borders = {0, len(data) // 2}
    for item in entities:
        borders |= {item["offset"], item["offset"] + item["length"]}
    points = sorted(borders)
    result = []
    for begin, end in pairwise(points):
        part = escape(data[begin * 2 : end * 2].decode("utf-16-le", "replace"))
        for item in entities:
            if not item["offset"] <= begin < item["offset"] + item["length"]:
                continue
            if item["type"] == "text_link" and item["url"].startswith(("http://", "https://")):
                part = f'<a href="{escape(item["url"])}">{part}</a>'
            elif item["type"] in _TAGS:
                tag = _TAGS[item["type"]]
                part = f"<{tag}>{part}</{tag}>"
        result.append(part)
    return "".join(result)


def _attachment(tg: FakeTelegram, raw: dict[str, Any]) -> str:
    for kind in ("animation", *media.KINDS):
        item = raw.get(kind)
        if not item:
            continue
        file = tg.state.files[(item[-1] if kind == "photo" else item)["file_id"]]
        if kind == "photo" and file.size <= 2 << 20:
            source = base64.b64encode(file.data).decode()
            mime = file.mime if file.mime.startswith("image/") else "image/jpeg"
            return f'<img alt="photo" src="data:{escape(mime)};base64,{source}">'
        return f'<div class="file">{kind}: {escape(file.name)} ({file.size} bytes)</div>'
    for kind in ("location", "contact", "dice"):
        if kind in raw:
            return f'<div class="file">{kind}: {escape(str(raw[kind]))}</div>'
    return ""


def _bubble(tg: FakeTelegram, event: Event, side: str, label: str = "") -> str:
    raw = event.data
    text = raw.get("text") or raw.get("caption") or ""
    entities = raw.get("entities") or raw.get("caption_entities") or []
    rows = raw.get("reply_markup", {}).get("inline_keyboard") or raw.get("_markup", {}).get(
        "keyboard"
    )
    keys = ""
    for row in rows or []:
        labels = [f"<span>{escape(button['text'])}</span>" for button in row]
        keys += f"<div>{''.join(labels)}</div>"
    parts = [
        _attachment(tg, raw),
        f'<div class="text">{_formatted(text, entities)}</div>' if text else "",
        f'<div class="keys">{keys}</div>' if keys else "",
    ]
    clock = time.strftime("%H:%M:%S", time.localtime(event.time))
    return (
        f'<div class="row {side}"><div class="bubble">{"".join(parts)}'
        f"<time>{escape(label)}#{raw['message_id']} {clock}</time></div></div>"
    )


def _event(tg: FakeTelegram, event: Event) -> str:
    data = event.data
    match event.kind:
        case "user" | "user_edit":
            return _bubble(tg, event, "user", "edited " if event.kind == "user_edit" else "")
        case "message":
            return _bubble(tg, event, "bot")
        case "edit":
            return _bubble(tg, event, "bot", "edited ")
        case "delete":
            return f'<div class="note">message #{data["message_id"]} deleted</div>'
        case "press":
            return f'<div class="note">pressed <b>{escape(data["label"])}</b></div>'
        case "answer":
            if not data["text"]:
                return ""
            kind = "alert" if data["show_alert"] else "toast"
            return f'<div class="note">{kind}: {escape(data["text"])}</div>'
        case "action":
            return f'<div class="note">{escape(data["action"])}…</div>'
        case "reaction":
            return f'<div class="note">reaction {escape(" ".join(data["emoji"]))}</div>'
        case "error":
            title = "Injected by the test" if data["injected"] else "Telegram refused"
            params = "\n".join(f"{key} = {value[:1000]}" for key, value in data["params"].items())
            return (
                f'<div class="error"><b>{title}: {escape(data["method"])}</b><br>'
                f"{data['code']} {escape(data['description'])}<pre>{escape(params)}</pre></div>"
            )
    return f'<div class="note">the bot was {escape(event.kind)}</div>'


def render(tg: FakeTelegram, title: str) -> str:
    """Render all chats of the fake Telegram."""
    state = tg.state
    with state.lock:
        sections = []
        for person in state.people.values():
            events = [_event(tg, event) for event in state.log if event.chat_id == person.id]
            sections.append(f"<h2>{escape(person.first_name)}</h2>{''.join(events)}")
        other = [_event(tg, event) for event in state.log if event.chat_id not in state.people]
        if other:
            sections.append(f"<h2>Outside of chats</h2>{''.join(other)}")
        refused = len(tg.errors)
        messages = sum(event.kind == "message" for event in state.log)
        notes = "".join(f'<div class="error">{escape(problem)}</div>' for problem in state.problems)
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(title)}</title><style>{_STYLE}</style></head><body><main>"
        f'<h1>{escape(title)}</h1><div class="meta">Messages from the bot: {messages}, '
        f"refused requests: {refused}</div>{notes}{''.join(sections)}</main></body></html>\n"
    )
