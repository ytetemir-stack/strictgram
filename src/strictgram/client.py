"""The user's side of the chat: what a test does and sees."""

from __future__ import annotations

import copy
import os
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import entities as ent
from . import media
from .errors import StrictgramError
from .state import Event, Json, Person

if TYPE_CHECKING:
    from .fake import FakeTelegram

Text = str | re.Pattern[str]
Data = bytes | str | os.PathLike[str]


def _matches(wanted: Text | None, actual: str) -> bool:
    if wanted is None:
        return True
    if isinstance(wanted, str):
        return wanted in actual
    return wanted.search(actual) is not None


def _show(wanted: Text | None) -> str:
    if wanted is None:
        return ""
    return f" with {wanted!r}" if isinstance(wanted, str) else f" matching /{wanted.pattern}/"


def _is_label(wanted: Text, label: str) -> bool:
    return label == wanted if isinstance(wanted, str) else wanted.search(label) is not None


@dataclass(frozen=True)
class Button:
    """A button of an inline keyboard."""

    text: str
    raw: Json

    @property
    def data(self) -> str | None:
        return self.raw.get("callback_data")

    @property
    def url(self) -> str | None:
        return self.raw.get("url")


@dataclass(frozen=True)
class Format:
    """A formatted part of a message, for example ("bold", "Total")."""

    type: str
    text: str
    url: str | None = None
    language: str | None = None


@dataclass(frozen=True)
class Answer:
    """What the user sees after pressing a button: a toast or an alert."""

    text: str
    show_alert: bool
    url: str


class Message:
    """A message as the user saw it at one moment.

    Later edits do not change this object; :meth:`refresh` returns the current version.
    """

    def __init__(self, user: User, raw: Json) -> None:
        self._user = user
        self.raw = raw

    def __repr__(self) -> str:
        buttons = f" buttons={self.labels}" if self.labels else ""
        return f"<Message {self.id} {_describe(self.raw)}{buttons}>"

    @property
    def id(self) -> int:
        message_id: int = self.raw["message_id"]
        return message_id

    @property
    def text(self) -> str:
        """The text or the caption, without markup."""
        text: str = self.raw.get("text") or self.raw.get("caption") or ""
        return text

    @property
    def formats(self) -> list[Format]:
        """Formatted parts of the text in order."""
        items = self.raw.get("entities") or self.raw.get("caption_entities") or []
        return [
            Format(
                item["type"],
                ent.utf16_slice(self.text, item["offset"], item["length"]),
                item.get("url"),
                item.get("language"),
            )
            for item in items
        ]

    @property
    def kind(self) -> str:
        """ "text", "photo", "document", "location" and so on."""
        kinds = ("text", *media.KINDS, "location", "contact", "dice")
        if "animation" in self.raw:
            return "animation"
        return next((kind for kind in kinds if kind in self.raw), "unknown")

    @property
    def file(self) -> media.File:
        """The attached file with its real content."""
        item = self.raw.get(self.kind)
        if self.kind == "photo" and item:
            item = item[-1]
        if self.kind not in media.KINDS or not item:
            raise StrictgramError(f"{self!r} has no file")
        return self._user._tg.state.files[item["file_id"]]

    @property
    def keyboard(self) -> list[list[Button]]:
        """Rows of the inline keyboard."""
        rows = self.raw.get("reply_markup", {}).get("inline_keyboard", [])
        return [[Button(button["text"], button) for button in row] for row in rows]

    @property
    def labels(self) -> list[list[str]]:
        """Labels of the inline keyboard, row by row."""
        return [[button.text for button in row] for row in self.keyboard]

    @property
    def reply_to(self) -> int | None:
        """Id of the message this one replies to."""
        target = self.raw.get("reply_to_message")
        return target["message_id"] if target else None

    @property
    def deleted(self) -> bool:
        with self._user._tg.state.lock:
            return (self._user.id, self.id) not in self._user._tg.state.messages

    def refresh(self) -> Message:
        """The message as it looks now."""
        with self._user._tg.state.lock:
            raw = self._user._tg.state.messages.get((self._user.id, self.id))
            if raw is None:
                raise StrictgramError(f"{self!r} was deleted")
            return Message(self._user, copy.deepcopy(raw))

    def button(self, label: Text) -> Button:
        """Find a button by its exact label or a pattern."""
        for row in self.keyboard:
            for button in row:
                if _is_label(label, button.text):
                    return button
        raise StrictgramError(f"No button {label!r} in {self!r}")

    def press(self, label: Text) -> Press:
        """Press a button of this message, as it looks now."""
        return self._user._press_inline(self.refresh(), label)


class Press:
    """A pressed inline button."""

    def __init__(self, user: User, query_id: str, label: str) -> None:
        self._user = user
        self._query_id = query_id
        self.label = label

    def answer(self, timeout: float | None = None) -> Answer:
        """Wait until the bot answers the press; until then the button shows a spinner."""
        event = self._user._wait(
            lambda event: event.kind == "answer" and event.data["query_id"] == self._query_id,
            f"an answer to the button {self.label!r} (answerCallbackQuery)",
            timeout,
            start=0,
        )
        return _answer(event)


def _answer(event: Event) -> Answer:
    return Answer(event.data["text"], event.data["show_alert"], event.data["url"])


def _describe(raw: Json) -> str:
    kinds = (*media.KINDS, "location", "contact", "dice")
    kind = next((kind for kind in kinds if kind in raw), None)
    text = raw.get("text") or raw.get("caption") or ""
    if len(text) > 200:
        text = text[:200] + "…"
    parts = [f"[{kind}]"] if kind else []
    if text or not parts:
        parts.append(repr(text))
    return " ".join(parts)


class User:
    """A person who talks to the bot in a private chat."""

    def __init__(self, tg: FakeTelegram, person: Person) -> None:
        self._tg = tg
        self._person = person
        # Position in the event log per kind of expectation.
        self._seen: dict[str, int] = {}
        self._last_action = 0

    def __repr__(self) -> str:
        return f"<User {self.name} {self.id}>"

    @property
    def id(self) -> int:
        return self._person.id

    @property
    def name(self) -> str:
        return self._person.first_name

    @property
    def mention(self) -> Json:
        """The user as a Bot API User object."""
        return self._person.api()

    @property
    def messages(self) -> list[Message]:
        """Everything that is visible in the chat now, oldest first."""
        with self._tg.state.lock:
            return [
                Message(self, copy.deepcopy(raw))
                for (chat_id, _), raw in sorted(self._tg.state.messages.items())
                if chat_id == self.id
            ]

    @property
    def keyboard(self) -> list[list[str]]:
        """Labels of the reply keyboard under the input field."""
        with self._tg.state.lock:
            return [[button["text"] for button in row] for row in self._person.keyboard or []]

    # --- actions ---

    def _deliver(self, content: Json, reply_to: Message | None = None) -> Message:
        state = self._tg.state
        with state.lock:
            if self._person.blocked:
                raise StrictgramError(f"{self.name} blocked the bot; call unblock() first")
            self._person.started = True
            message: Json = {
                "message_id": state.new_message_id(),
                "from": self._person.api(),
                "chat": self._person.chat(),
                "date": int(time.time()),
                **content,
                "_locked": True,
            }
            if reply_to is not None:
                message["reply_to_message"] = {
                    key: value
                    for key, value in reply_to.raw.items()
                    if key != "reply_to_message" and not key.startswith("_")
                }
            state.messages[self.id, message["message_id"]] = message
            self._last_action = state.record("user", self.id, message).seq
            public = {key: value for key, value in message.items() if not key.startswith("_")}
            state.push_update("message", public)
            return Message(self, copy.deepcopy(message))

    @staticmethod
    def _typed(text: str, limit: int, name: str) -> Json:
        text = text.strip()
        if len(text) > limit:
            raise ValueError(f"Telegram apps do not let a user send more than {limit} characters")
        if not text:
            return {}
        items = ent.to_api(ent.find_entities(text), lambda user_id: None)
        entities = {"entities" if name == "text" else "caption_entities": items} if items else {}
        return {name: text, **entities}

    def send(self, text: str, *, reply_to: Message | None = None) -> Message:
        """Type a message and send it."""
        content = self._typed(text, 4096, "text")
        if not content:
            raise ValueError("Telegram apps do not send empty messages")
        return self._deliver(content, reply_to)

    def start(self, payload: str = "") -> Message:
        """Open the bot and press Start, with an optional deep link payload."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{0,64}", payload):
            raise ValueError("A deep link payload is up to 64 characters of A-Z, a-z, 0-9, _ and -")
        return self.send(f"/start {payload}".strip())

    def _file(self, kind: str, data: Data, name: str) -> media.File:
        if not isinstance(data, bytes):
            path = Path(data)
            data, name = path.read_bytes(), name or path.name
        with self._tg.state.lock:
            return self._tg.state.add_file(kind, data, name)

    def _send_file(
        self, kind: str, data: Data, name: str, caption: str, options: dict[str, Any]
    ) -> Message:
        file = self._file(kind, data, name)
        fields = self._tg.methods._media_fields(file, kind, options)
        return self._deliver(fields | self._typed(caption, 1024, "caption"))

    def send_photo(self, photo: Data | None = None, caption: str = "") -> Message:
        """Send a picture; without an argument, a small built-in one."""
        return self._send_file("photo", photo or PIXEL, "" if photo else "photo.png", caption, {})

    def send_album(self, photos: Iterable[Data], caption: str = "") -> list[Message]:
        """Send several photos at once: the bot gets one update per photo."""
        group = {"media_group_id": str(10**16 + self._tg.state.new_id())}
        result = []
        for index, photo in enumerate(photos):
            fields = self._tg.methods._media_fields(self._file("photo", photo, ""), "photo", {})
            text = self._typed(caption, 1024, "caption") if index == 0 else {}
            result.append(self._deliver(fields | group | text))
        return result

    def send_document(self, data: Data, name: str = "", caption: str = "") -> Message:
        return self._send_file("document", data, name, caption, {})

    def send_voice(self, data: Data, duration: int = 1) -> Message:
        return self._send_file("voice", data, "", "", {"duration": duration})

    def send_audio(self, data: Data, name: str = "", duration: int = 1) -> Message:
        return self._send_file("audio", data, name, "", {"duration": duration})

    def send_video(
        self, data: Data, name: str = "", caption: str = "", duration: int = 1
    ) -> Message:
        return self._send_file("video", data, name, caption, {"duration": duration})

    def send_location(self, latitude: float, longitude: float) -> Message:
        return self._deliver({"location": {"latitude": latitude, "longitude": longitude}})

    def send_contact(self, phone: str = "+15550100", *, own: bool = True) -> Message:
        """Share a contact, by default the user's own."""
        contact: Json = {"phone_number": phone, "first_name": self.name}
        if own:
            contact["user_id"] = self.id
        return self._deliver({"contact": contact})

    def edit(self, message: Message, text: str) -> Message:
        """Edit a message the user sent earlier."""
        state = self._tg.state
        with state.lock:
            current = message.refresh().raw
            if current["from"]["id"] != self.id or "text" not in current:
                raise ValueError("Only the user's own text messages can be edited")
            current.pop("entities", None)
            current |= self._typed(text, 4096, "text") | {"edit_date": int(time.time())}
            state.messages[self.id, message.id] = current
            self._last_action = state.record("user_edit", self.id, current).seq
            public = {key: value for key, value in current.items() if not key.startswith("_")}
            state.push_update("edited_message", public)
            return Message(self, copy.deepcopy(current))

    def block(self) -> None:
        """Stop the bot: it can no longer write to this user."""
        self._set_blocked(True)

    def unblock(self) -> None:
        self._set_blocked(False)

    def _set_blocked(self, blocked: bool) -> None:
        state = self._tg.state
        with state.lock:
            if self._person.blocked == blocked:
                return
            self._person.blocked = blocked
            state.record("blocked" if blocked else "unblocked", self.id, {})
            member: Json = {"user": state.bot, "status": "member"}
            kicked: Json = {"user": state.bot, "status": "kicked", "until_date": 0}
            old, new = (member, kicked) if blocked else (kicked, member)
            state.push_update(
                "my_chat_member",
                {
                    "chat": self._person.chat(),
                    "from": self._person.api(),
                    "date": int(time.time()),
                    "old_chat_member": old,
                    "new_chat_member": new,
                },
            )

    def press(self, label: Text, timeout: float | None = None) -> Press | Message:
        """Press a button, waiting for it to appear.

        Looks for an inline button in the newest messages first, then at the reply
        keyboard. A reply keyboard button sends its label as a message.
        """
        state = self._tg.state
        deadline = time.monotonic() + self._timeout(timeout)
        with state.lock:
            while True:
                for message in reversed(self.messages):
                    if any(_is_label(label, item.text) for row in message.keyboard for item in row):
                        return self._press_inline(message, label)
                for row in self._person.keyboard or []:
                    for button in row:
                        if _is_label(label, button["text"]):
                            return self._press_reply(button)
                if not self._keep_waiting(deadline):
                    break
        labels = [button.text for item in self.messages for row in item.keyboard for button in row]
        raise self._failure(
            f"{self.name} can't find the button {label!r}",
            f"Inline buttons in the chat: {labels}\nReply keyboard: {self.keyboard}",
        )

    def _press_reply(self, button: Json) -> Message:
        if self._person.keyboard_once:
            self._person.keyboard = None
        if button.get("request_contact"):
            return self.send_contact()
        special = [key for key in button if key.startswith("request_") or key == "web_app"]
        if any(button[key] for key in special):
            raise StrictgramError(
                f"The button {button['text']!r} asks for {', '.join(special)}; "
                "send it directly, for example with send_location()"
            )
        return self._deliver(self._typed(button["text"], 4096, "text"))

    def _press_inline(self, message: Message, label: Text) -> Press:
        button = message.button(label)
        if button.data is None:
            action = next((key for key in button.raw if key not in ("text", "style")), "nothing")
            raise StrictgramError(
                f"The button {button.text!r} does not send anything to the bot, it is a "
                f"{action!r} button: {button.raw}"
            )
        state = self._tg.state
        with state.lock:
            query_id = str(10**18 + state.new_id())
            state.callbacks[query_id] = {
                "chat_id": self.id,
                "label": button.text,
                "answered": False,
            }
            data = {"label": button.text, "data": button.data, "message_id": message.id}
            self._last_action = state.record("press", self.id, data).seq
            public = {key: val for key, val in message.raw.items() if not key.startswith("_")}
            state.push_update(
                "callback_query",
                {
                    "id": query_id,
                    "from": self._person.api(),
                    "message": public,
                    "chat_instance": str(self.id * 7919),
                    "data": button.data,
                },
            )
        return Press(self, query_id, button.text)

    # --- expectations ---

    def _timeout(self, timeout: float | None) -> float:
        return self._tg.timeout if timeout is None else timeout

    def _keep_waiting(self, deadline: float) -> bool:
        """Wait for news. Return False when there is no point in waiting longer."""
        remaining = deadline - time.monotonic()
        if remaining <= 0 or self._tg._bot_is_dead():
            return False
        self._tg.state.changed.wait(min(remaining, 0.1))
        return True

    def _wait(
        self,
        accept: Callable[[Event], bool],
        what: str,
        timeout: float | None,
        *,
        cursor: str = "",
        start: int | None = None,
    ) -> Event:
        state = self._tg.state
        position = self._seen.get(cursor, 0) if start is None else start
        deadline = time.monotonic() + self._timeout(timeout)
        with state.lock:
            while True:
                while position < len(state.log):
                    event = state.log[position]
                    position += 1
                    if event.chat_id == self.id and accept(event):
                        if cursor:
                            self._seen[cursor] = position
                        return event
                if not self._keep_waiting(deadline):
                    break
        raise self._failure(f"{self.name} did not get {what} in {self._timeout(timeout):g} s")

    def _failure(self, headline: str, details: str = "") -> StrictgramError:
        """Explain what happened instead of what the test expected."""
        lines = [headline]
        if details:
            lines.append(details)
        with self._tg.state.lock:
            recent = [
                event
                for event in self._tg.state.log[self._last_action :]
                if event.chat_id == self.id
            ]
        lines.append("Since the last action of the user:")
        lines += [f"  {describe(event)}" for event in recent] or ["  nothing"]
        lines += self._tg._diagnostics()
        return StrictgramError("\n".join(lines))

    def expect(
        self, text: Text | None = None, *, kind: str | None = None, timeout: float | None = None
    ) -> Message:
        """Wait for the next message from the bot that matches, and return it.

        ``text`` is a part of the text or caption, or a compiled pattern. Messages that
        do not match are skipped, and the next call continues after the returned one.
        """

        def accept(event: Event) -> bool:
            if event.kind != "message":
                return False
            message = Message(self, event.data)
            return kind in (None, message.kind) and _matches(text, message.text)

        what = f"a {kind or 'message'}{_show(text)}"
        return Message(self, self._wait(accept, what, timeout, cursor="message").data)

    def expect_edit(
        self,
        text: Text | None = None,
        *,
        of: Message | None = None,
        timeout: float | None = None,
    ) -> Message:
        """Wait until the bot edits a message, and return the new version."""

        def accept(event: Event) -> bool:
            return (
                event.kind == "edit"
                and (of is None or event.data["message_id"] == of.id)
                and _matches(text, Message(self, event.data).text)
            )

        what = f"an edited message{_show(text)}"
        return Message(self, self._wait(accept, what, timeout, cursor="edit").data)

    def expect_deleted(self, message: Message, timeout: float | None = None) -> None:
        """Wait until the bot deletes the message."""
        self._wait(
            lambda event: event.kind == "delete" and event.data["message_id"] == message.id,
            f"the deletion of {message!r}",
            timeout,
            start=0,
        )

    def expect_answer(self, text: Text | None = None, timeout: float | None = None) -> Answer:
        """Wait for a toast or an alert after a button press."""
        event = self._wait(
            lambda event: event.kind == "answer" and _matches(text, event.data["text"]),
            f"an answer to a button press{_show(text)}",
            timeout,
            cursor="answer",
        )
        return _answer(event)

    def expect_action(self, action: str = "typing", timeout: float | None = None) -> None:
        """Wait for a status such as "typing" or "upload_document"."""
        self._wait(
            lambda event: event.kind == "action" and event.data["action"] == action,
            f"the chat action {action!r}",
            timeout,
            cursor="action",
        )

    def expect_reaction(self, emoji: str, timeout: float | None = None) -> None:
        """Wait until the bot reacts to a message."""
        self._wait(
            lambda event: event.kind == "reaction" and emoji in event.data["emoji"],
            f"the reaction {emoji}",
            timeout,
            cursor="reaction",
        )

    def expect_silence(self, seconds: float = 0.5) -> None:
        """Check that the bot sends nothing new for a while."""
        state = self._tg.state
        position = self._seen.get("message", 0)
        deadline = time.monotonic() + seconds
        with state.lock:
            while True:
                for event in state.log[position:]:
                    if event.chat_id == self.id and event.kind == "message":
                        raise self._failure(f"{self.name} expected silence")
                position = len(state.log)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return
                state.changed.wait(remaining)


def describe(event: Event) -> str:
    """One line about an event, for error messages."""
    data = event.data
    match event.kind:
        case "user":
            return f"user sent {_describe(data)}"
        case "user_edit":
            return f"user edited message {data['message_id']}: {_describe(data)}"
        case "press":
            return f"user pressed {data['label']!r}"
        case "message" | "edit":
            verb = "bot sent" if event.kind == "message" else "bot edited"
            rows = data.get("reply_markup", {}).get("inline_keyboard", [])
            labels = [[button["text"] for button in row] for row in rows]
            return f"{verb} {data['message_id']}: {_describe(data)}" + (
                f" {labels}" if labels else ""
            )
        case "delete":
            return f"bot deleted {data['message_id']}: {_describe(data)}"
        case "answer":
            return f"bot answered the press: {data['text']!r}"
        case "action":
            return f"bot is {data['action']}"
        case "reaction":
            return f"bot reacted with {' '.join(data['emoji']) or 'nothing'}"
        case "error":
            return f"Telegram refused {data['method']}: {data['code']} {data['description']}"
    return f"user {event.kind} the bot"


# A 2x2 PNG, used when a test needs any photo.
PIXEL = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000002000000020802000000fdd49a730000"
    "001049444154789c63d05afd0e88182014002e52070d01d6e9740000000049454e44ae"
    "426082"
)
