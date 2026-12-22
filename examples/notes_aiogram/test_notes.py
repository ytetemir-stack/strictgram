import sys
from pathlib import Path

import pytest

BOT = [sys.executable, Path(__file__).with_name("bot.py")]


@pytest.fixture
def bob(tg):
    with tg.run_bot(BOT, env={"BOT_TOKEN": tg.token}):
        bob = tg.user("Bob")
        bob.start()
        assert bob.expect().text == "I keep your notes."
        yield bob


def test_write_and_export(bob):
    assert bob.keyboard == [["New note", "Export"], ["Share my phone"]]
    bob.press("New note")
    bob.expect("Send me the text")
    bob.send("Купить молоко 🥛")
    bob.expect("Saved")

    bob.press("Export")
    exported = bob.expect(kind="document")
    assert exported.file.name == "заметки.txt"
    assert exported.file.data.decode() == "Купить молоко 🥛"


def test_delete(bob):
    bob.press("New note")
    bob.expect("Send me the text")  # aiogram handles updates in parallel, so wait as a human would
    bob.send("secret")
    saved = bob.expect("Saved")
    assert saved.press("Delete").answer().show_alert
    bob.expect_deleted(saved)
    bob.press("Export")
    bob.expect("There are no notes yet")


def test_import(bob):
    bob.send_document(b"one\ntwo", "old.txt")
    bob.expect("Imported 2 notes from old.txt")


def test_contact(bob):
    bob.press("Share my phone")
    bob.expect("I will call +1555")
