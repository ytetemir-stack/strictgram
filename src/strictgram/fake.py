"""The entry point: a fake Telegram that a test controls."""

from __future__ import annotations

import os
import re
import threading
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from . import report
from .client import Text, User, _matches
from .errors import ApiError, StrictgramError
from .methods import Methods
from .runner import BotProcess, BotThread
from .server import Server
from .state import Event, Fault, Person, State

DEFAULT_TOKEN = "4242424242:AAFakeTokenForStrictgramTestsOnly00"


class FakeTelegram:
    """A Telegram with one bot and as many users as the test needs.

    Use it as a context manager::

        with FakeTelegram() as tg, tg.run_bot([sys.executable, "bot.py"]):
            alice = tg.user("Alice")
            alice.send("/start")
            alice.expect("Welcome").press("Catalog")

    On a successful exit it calls :meth:`check`, which fails the test if the bot made
    requests that the real Telegram would refuse.
    """

    def __init__(
        self,
        *,
        token: str = DEFAULT_TOKEN,
        bot_name: str = "Test Bot",
        bot_username: str = "strict_test_bot",
        timeout: float = 5.0,
        port: int = 0,
    ) -> None:
        self.token = token
        #: How long expectations wait, in seconds.
        self.timeout = timeout
        self.state = State(token, bot_name, bot_username)
        self._server = Server(self.state, port)
        self.methods: Methods = self._server.methods
        self._thread = threading.Thread(
            target=self._server.serve_forever, args=(0.05,), name="strictgram", daemon=True
        )
        self._thread.start()
        self._bot: BotProcess | BotThread | None = None
        self._next_user_id = 700_000_001
        self._allowed: list[Text] = []

    # --- addresses ---

    @property
    def url(self) -> str:
        """The address to use instead of https://api.telegram.org."""
        return self._server.url

    @property
    def base_url(self) -> str:
        """``base_url`` for python-telegram-bot."""
        return f"{self.url}/bot"

    @property
    def base_file_url(self) -> str:
        """``base_file_url`` for python-telegram-bot."""
        return f"{self.url}/file/bot"

    # --- lifetime ---

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if kind is None:
                self.check()
        finally:
            self.close()

    def close(self) -> None:
        """Stop the server."""
        with self.state.lock:
            self.state.closing = True
            self.state.changed.notify_all()
        self._server.shutdown()
        self._server.server_close()

    # --- the bot ---

    @contextmanager
    def run_bot(
        self,
        command: Sequence[str | os.PathLike[str]] | Callable[[], Awaitable[object]],
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | os.PathLike[str] | None = None,
        redirect: bool = True,
        startup_timeout: float = 30.0,
    ) -> Iterator[BotProcess | BotThread]:
        """Start the bot, wait until it asks for updates, and stop it at the end.

        ``command`` is a program, such as ``[sys.executable, "bot.py"]``, or a coroutine
        function that runs the bot in this process. For a Python program strictgram
        redirects requests to api.telegram.org to itself; ``redirect=False`` turns that
        off for bots that take the server address from their settings.
        """
        if self._bot is not None:
            raise RuntimeError("A bot is already running")
        polls = self.state.polls
        bot: BotProcess | BotThread
        if callable(command):
            bot = BotThread(command)
        else:
            bot = BotProcess(command, url=self.url, env=env, cwd=cwd, redirect=redirect)
        self._bot = bot
        try:
            self._wait_for_polling(bot, polls, startup_timeout)
            yield bot
            if bot.crash:
                raise StrictgramError("\n".join([bot.crash, *self._diagnostics()]))
            self._settle()
        finally:
            with self.state.lock:  # let a waiting getUpdates go, so that the bot stops fast
                self.state.closing = True
                self.state.changed.notify_all()
            bot.stop()
            self._bot = None
            with self.state.lock:
                self.state.closing = False

    def _wait_for_polling(
        self, bot: BotProcess | BotThread, polls: int, startup_timeout: float
    ) -> None:
        deadline = time.monotonic() + startup_timeout
        with self.state.lock:
            while self.state.polls == polls:
                if bot.crash:
                    reason = bot.crash
                elif time.monotonic() > deadline:
                    reason = f"the bot did not call getUpdates in {startup_timeout:g} s"
                else:
                    self.state.changed.wait(0.05)
                    continue
                raise StrictgramError("\n".join([reason, *self._diagnostics()]))

    def _bot_is_dead(self) -> bool:
        return self._bot is not None and self._bot.crash is not None

    def _diagnostics(self) -> list[str]:
        """What is known about the state of the bot, for error messages."""
        lines = [f"Note: {problem}" for problem in self.state.problems]
        if self._bot is None:
            return lines
        if self._bot.crash:
            lines.append(f"Note: {self._bot.crash}")
        output = self._bot.output.strip().splitlines()[-30:]
        if output:
            lines.append("Last output of the bot:")
            lines += [f"  {line}" for line in output]
        return lines

    # --- people and content ---

    def user(
        self,
        name: str = "Alice",
        *,
        id: int | None = None,
        username: str | None = None,
        language_code: str | None = "en",
        started: bool = False,
    ) -> User:
        """Create a user. ``started=True`` means that they talked to the bot before."""
        with self.state.lock:
            if id is None:
                id = self._next_user_id
                self._next_user_id += 1
            if id in self.state.people:
                raise ValueError(f"User {id} already exists")
            person = Person(id, name, username, language_code, started=started)
            self.state.people[id] = person
            return User(self, person)

    def serve_url(self, url: str, data: bytes | str | os.PathLike[str], name: str = "") -> None:
        """Provide the file that the bot will ask Telegram to download from this URL."""
        name = name or url.partition("?")[0].rpartition("/")[2]
        content = data if isinstance(data, bytes) else Path(data).read_bytes()
        self.state.urls[url] = (name, content)

    def roll_dice(self, *values: int) -> None:
        """Set the results of the next sendDice calls. The default result is 1."""
        self.state.dice.extend(values)

    # --- failures on demand ---

    def fail_next(
        self,
        method: str,
        code: int = 500,
        description: str = "Internal Server Error",
        *,
        times: int = 1,
    ) -> None:
        """Make the next calls of a method fail. "*" means any method."""
        self._add_fault(method, ApiError(code, description), times)

    def flood(self, method: str, retry_after: int = 1, *, times: int = 1) -> None:
        """Answer the next calls of a method with 429 Too Many Requests."""
        error = ApiError(429, f"Too Many Requests: retry after {retry_after}")
        error.retry_after = retry_after
        self._add_fault(method, error, times)

    def _add_fault(self, method: str, error: ApiError, times: int) -> None:
        with self.state.lock:
            self.state.faults.append(Fault(method, error, times))

    # --- verdict ---

    def calls(self, method: str) -> list[dict[str, Any]]:
        """Raw parameters of every call the bot made to a method."""
        with self.state.lock:
            return [params for name, params in self.state.calls if name.lower() == method.lower()]

    @property
    def errors(self) -> list[str]:
        """Errors Telegram returned to the bot, without those the test injected."""
        with self.state.lock:
            return [_error_line(event) for event in self._error_events()]

    def _error_events(self) -> list[Event]:
        return [
            event
            for event in self.state.log
            if event.kind == "error" and not event.data["injected"]
        ]

    def allow_error(self, description: Text) -> None:
        """Do not fail the test because of errors with this text or pattern."""
        self._allowed.append(description)

    def expect_error(self, description: Text, timeout: float | None = None) -> None:
        """Wait until Telegram refuses a request with this text, and allow the error."""
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        with self.state.lock:
            while not any(
                _matches(description, event.data["description"]) for event in self._error_events()
            ):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise StrictgramError(
                        f"Telegram did not refuse anything with {description!r}; "
                        f"errors so far: {self.errors or 'none'}"
                    )
                self.state.changed.wait(remaining)
        self.allow_error(description)

    def _unanswered(self) -> list[str]:
        return [query["label"] for query in self.state.callbacks.values() if not query["answered"]]

    def _settle(self, quiet: float = 0.1, timeout: float = 1.0) -> None:
        """Let the bot finish its handlers, so that late mistakes are not missed."""
        state = self.state
        now = begin = time.monotonic()
        with state.lock:
            while now - begin < timeout and not self._bot_is_dead():
                busy = state.updates or self._unanswered()
                if not busy and now - max(state.last_call, begin) >= quiet:
                    break
                state.changed.wait(0.02)
                now = time.monotonic()

    def check(self) -> None:
        """Fail if the bot did something that would go wrong with the real Telegram."""
        with self.state.lock:
            found = [
                _error_line(event)
                for event in self._error_events()
                if not any(_matches(text, event.data["description"]) for text in self._allowed)
            ]
            found += self.state.problems
            found += [
                f"The bot never answered the button {label!r} (answerCallbackQuery), "
                "so the user keeps seeing a loading spinner"
                for label in self._unanswered()
            ]
        if found:
            unique = list(dict.fromkeys(found))
            raise StrictgramError(
                "The bot would misbehave with the real Telegram:\n"
                + "\n".join(f"  - {line}" for line in unique)
            )

    def save_report(self, path: str | os.PathLike[str], title: str = "strictgram") -> Path:
        """Write the chats as an HTML page, with refused requests shown in place."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report.render(self, title), encoding="utf-8")
        return path


def _error_line(event: Event) -> str:
    data = event.data
    shown = {
        key: value if len(value) <= 100 else value[:100] + "…"
        for key, value in data["params"].items()
        if key in ("text", "caption", "message_id", "callback_query_id", "file_id", "parse_mode")
        or (key == "reply_markup" and "utton" in data["description"].replace("BUTTON", "utton"))
    }
    arguments = re.sub(r"\s+", " ", ", ".join(f"{key}={value!r}" for key, value in shown.items()))
    return f"{data['method']}({arguments}): {data['code']} {data['description']}"
