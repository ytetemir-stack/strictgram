"""The pytest plugin: the ``tg`` fixture and reports of failed tests."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from .fake import FakeTelegram

_FAKE = pytest.StashKey[FakeTelegram]()


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("strictgram")
    group.addoption(
        "--strictgram-report",
        metavar="DIR",
        help="save the chats of failed tests to DIR as HTML pages",
    )
    group.addoption(
        "--strictgram-report-all",
        action="store_true",
        help="with --strictgram-report, save the chats of passed tests too",
    )
    parser.addini("strictgram_timeout", "seconds that expectations wait (default: 5)", default="5")


@pytest.fixture
def tg(request: pytest.FixtureRequest) -> Iterator[FakeTelegram]:
    """A fake Telegram. At the end of the test it checks what the bot did."""
    fake = FakeTelegram(timeout=float(request.config.getini("strictgram_timeout")))
    request.node.stash[_FAKE] = fake
    try:
        yield fake
        if not request.node.stash.get(_FAILED, False):
            fake.check()
    finally:
        fake.close()


_FAILED = pytest.StashKey[bool]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Iterator[None]:
    result: pytest.TestReport = yield  # type: ignore[assignment]
    failed = item.stash.get(_FAILED, False) or result.failed
    item.stash[_FAILED] = failed
    directory = item.config.getoption("--strictgram-report")
    fake = item.stash.get(_FAKE, None)
    wanted = failed or item.config.getoption("--strictgram-report-all")
    if fake is not None and directory and wanted and call.when == "teardown":
        name = re.sub(r"[^\w.-]+", "_", item.nodeid).strip("_")
        path = fake.save_report(Path(directory) / f"{name}.html", item.nodeid)
        result.sections.append(("strictgram report", str(path)))
    return result  # type: ignore[return-value]
