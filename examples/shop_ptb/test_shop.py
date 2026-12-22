import re
import sys
from pathlib import Path

import pytest

BOT = [sys.executable, Path(__file__).with_name("bot.py")]


@pytest.fixture
def alice(tg):
    with tg.run_bot(BOT, env={"BOT_TOKEN": tg.token}):
        yield tg.user("Alice <3")


def test_order(alice):
    alice.start()
    hello = alice.expect("Hi")
    assert hello.text == "Hi, Alice <3!"
    assert ("bold", "Alice <3") in [(part.type, part.text) for part in hello.formats]

    menu = alice.expect("Choose your coffee")
    assert menu.press(re.compile("Latte")).answer().text == "Latte added"
    alice.expect_edit("Total: 1200 ₸")
    menu.press(re.compile("Raf"))
    cart = alice.expect_edit("Total: 2700 ₸", of=menu)
    assert cart.labels[-1] == ["Clear", "Checkout"]

    alice.press("Checkout")
    receipt = alice.expect("Your receipt", kind="document")
    assert receipt.file.name == "receipt.csv"
    assert receipt.file.data.decode() == "Latte;1\nRaf & honey;1"
    assert menu.refresh().keyboard == []


def test_clear(alice):
    alice.start()
    alice.press(re.compile("Espresso"))
    alice.expect_edit("Total: 700 ₸")
    alice.press("Clear")
    assert "Checkout" not in str(alice.expect_edit("Choose your coffee").labels)


def test_photo_is_downloaded(alice):
    photo = alice.send_photo()
    reply = alice.expect("Nice cup! 2×2")
    assert f"{photo.file.size} bytes" in reply.text
    assert reply.reply_to == photo.id


def test_two_people_have_separate_carts(tg, alice):
    bob = tg.user("Bob")
    alice.start()
    bob.start()
    alice.press(re.compile("Latte"))
    alice.expect_edit("Total: 1200")
    bob.press(re.compile("Espresso"))
    bob.expect_edit("Total: 700")
