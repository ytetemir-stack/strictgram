"""Everything the fake server knows: people, messages, files and pending updates."""

from __future__ import annotations

import base64
import copy
import hashlib
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from . import media
from .errors import ApiError

Json = dict[str, Any]

# Updates Telegram does not send unless the bot asks for them in allowed_updates.
OPT_IN_UPDATES = ("chat_member", "message_reaction", "message_reaction_count")


@dataclass
class Person:
    """A user account that can talk to the bot."""

    id: int
    first_name: str
    username: str | None
    language_code: str | None
    started: bool = False
    blocked: bool = False
    keyboard: list[list[Json]] | None = None
    keyboard_once: bool = False

    def api(self) -> Json:
        user: Json = {"id": self.id, "is_bot": False, "first_name": self.first_name}
        if self.username:
            user["username"] = self.username
        if self.language_code:
            user["language_code"] = self.language_code
        return user

    def chat(self) -> Json:
        chat: Json = {"id": self.id, "first_name": self.first_name, "type": "private"}
        if self.username:
            chat["username"] = self.username
        return chat


@dataclass
class Event:
    """Something that happened in a chat, in the order it happened.

    Kinds: "user" (a message to the bot), "user_edit", "press", "message", "edit",
    "delete", "answer", "action", "reaction", "error", "blocked", "unblocked".
    """

    seq: int
    kind: str
    chat_id: int
    data: Json
    time: float = field(default_factory=time.time)


@dataclass
class Fault:
    """An error the test asked the server to return."""

    method: str
    error: ApiError
    times: int


class State:
    """Shared by the HTTP threads and the test. Use it under ``lock``."""

    def __init__(self, token: str, bot_name: str, bot_username: str) -> None:
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.token = token
        self.bot: Json = {
            "id": int(token.partition(":")[0]),
            "is_bot": True,
            "first_name": bot_name,
            "username": bot_username,
        }
        self.people: dict[int, Person] = {}
        self.messages: dict[tuple[int, int], Json] = {}
        self.files: dict[str, media.File] = {}
        self.urls: dict[str, tuple[str, bytes]] = {}
        self.callbacks: dict[str, Json] = {}
        self.log: list[Event] = []
        self.calls: list[tuple[str, Json]] = []
        self.problems: list[str] = []
        self.faults: list[Fault] = []
        self.dice: deque[int] = deque()
        self.settings: dict[Any, Any] = {}
        self.pinned: dict[int, list[int]] = {}

        self.updates: deque[Json] = deque()
        self.allowed_updates: list[str] = []
        self.polls = 0  # getUpdates calls so far
        self.poll_ticket = 0  # the newest getUpdates call wins
        self.last_call = 0.0  # when the bot last called any other method
        self.closing = False

        self._next_update_id = 1000
        self._next_message_id = 1
        self._next_id = 0

    # --- identifiers and files ---

    def new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def new_message_id(self) -> int:
        message_id = self._next_message_id
        self._next_message_id += 1
        return message_id

    def add_file(self, kind: str, data: bytes, name: str = "", mime: str = "") -> media.File:
        number = self.new_id()
        _, directory, default_name = media.KINDS[kind]
        name = name or default_name
        digest = hashlib.sha256(f"{number}:{kind}".encode()).digest()
        file = media.File(
            kind=kind,
            name=name,
            mime=mime or media.guess_mime(name),
            data=data,
            file_id="Fake" + base64.urlsafe_b64encode(digest * 2).decode().rstrip("="),
            unique_id="AQAD" + base64.urlsafe_b64encode(digest[:9]).decode(),
            path=f"{directory}/file_{number}{media.extension(name)}",
        )
        self.files[file.file_id] = file
        return file

    # --- events and updates ---

    def record(self, kind: str, chat_id: int, data: Json) -> Event:
        event = Event(len(self.log), kind, chat_id, copy.deepcopy(data))
        self.log.append(event)
        self.changed.notify_all()
        return event

    def problem(self, text: str) -> None:
        self.problems.append(text)

    def push_update(self, kind: str, payload: Json) -> None:
        """Queue an update for the bot, unless it asked not to receive this kind."""
        if self.allowed_updates:
            allowed = kind in self.allowed_updates
        else:
            allowed = kind not in OPT_IN_UPDATES
        if not allowed:
            self.problem(
                f"A {kind} update was not delivered: the bot called getUpdates with "
                f"allowed_updates={self.allowed_updates}"
            )
            return
        self._next_update_id += 1
        self.updates.append({"update_id": self._next_update_id, kind: copy.deepcopy(payload)})
        self.changed.notify_all()

    def get_updates(self, offset: int, limit: int, timeout: float) -> list[Json]:
        """Wait for updates like getUpdates does. The caller holds the lock."""
        self.polls += 1
        self.poll_ticket += 1
        ticket = self.poll_ticket
        self.changed.notify_all()
        if offset < 0:
            while len(self.updates) > -offset:
                self.updates.popleft()
        while self.updates and self.updates[0]["update_id"] < offset:
            self.updates.popleft()
        deadline = time.monotonic() + timeout
        while not self.updates and not self.closing:
            if self.poll_ticket != ticket:
                raise ApiError(
                    409,
                    "Conflict: terminated by other getUpdates request; "
                    "make sure that only one bot instance is running",
                )
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self.changed.wait(remaining)
        return copy.deepcopy(list(self.updates)[:limit])
