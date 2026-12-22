"""The pytest plugin, tested in a separate pytest run."""

from __future__ import annotations

SOURCE = """
from strictgram.methods import Params

def call(tg, **params):
    try:
        return tg._server.call(tg.token, "sendMessage", Params(params, {}))
    except Exception:
        return None

def test_good(tg):
    user = tg.user(started=True)
    call(tg, chat_id=str(user.id), text="hi")
    user.expect("hi")

def test_hidden_error(tg):
    call(tg, chat_id="5", text="hi")

def test_own_failure(tg):
    call(tg, chat_id="5", text="hi")
    assert 1 == 2
"""


def test_plugin(pytester):
    pytester.makepyfile(SOURCE)
    pytester.makeini("[pytest]\nstrictgram_timeout = 0.5")
    result = pytester.runpytest_subprocess("--strictgram-report=out", "-p", "no:xdist")
    # The test that failed by itself does not get a second error from the fixture.
    result.assert_outcomes(passed=2, failed=1, errors=1)
    result.stdout.fnmatch_lines(["*The bot would misbehave with the real Telegram:*"])
    names = sorted(path.name for path in (pytester.path / "out").iterdir())
    assert names == [
        "test_plugin.py_test_hidden_error.html",
        "test_plugin.py_test_own_failure.html",
    ]


def test_report_all(pytester):
    pytester.makepyfile(SOURCE)
    pytester.runpytest_subprocess(
        "--strictgram-report=out", "--strictgram-report-all", "-k", "good", "-p", "no:xdist"
    )
    assert len(list((pytester.path / "out").iterdir())) == 1
