"""This test fails on purpose: it is the example from the README.

pytest docs/demo --strictgram-report=reports
"""

import sys
from pathlib import Path

BOT = [sys.executable, Path(__file__).with_name("bot.py")]


def test_balance(tg):
    with tg.run_bot(BOT, env={"BOT_TOKEN": tg.token}):
        alice = tg.user("Alice <3")
        alice.start()
        balance = alice.expect("Balance: 0 ₸")
        assert balance.press("Refresh").answer().text == "Updated"
