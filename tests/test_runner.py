"""Bots run as programs or coroutines, without knowing about strictgram."""

from __future__ import annotations

import asyncio
import sys
import time

import pytest

from strictgram import StrictgramError

TELEBOT = """
import os, telebot
bot = telebot.TeleBot(os.environ["BOT_TOKEN"])

@bot.message_handler(commands=["start"])
def start(message):
    bot.reply_to(message, "telebot here")

@bot.message_handler(content_types=["document"])
def document(message):
    data = bot.download_file(bot.get_file(message.document.file_id).file_path)
    bot.reply_to(message, data.decode())

bot.infinity_polling()
"""

PTB = """
import asyncio, os
from telegram.ext import Application, CommandHandler, MessageHandler, filters

async def bad_markup(update, context):
    await update.message.reply_text("Price: 5.", parse_mode="MarkdownV2")

async def crash(update, context):
    print("about to crash")
    os._exit(3)

async def swallow(update, context):
    try:
        await update.message.reply_html("1 < 2")
    except Exception:
        await update.message.reply_text("ok")

async def late(update, context):
    sent = await update.message.reply_text("ok")
    await asyncio.sleep(0.05)
    await context.bot.edit_message_text("new", update.effective_chat.id, sent.id + 1)

app = Application.builder().token(os.environ["BOT_TOKEN"]).build()
app.add_handler(CommandHandler("bad", bad_markup))
app.add_handler(CommandHandler("crash", crash))
app.add_handler(CommandHandler("late", late))
app.add_handler(CommandHandler("swallow", swallow))
app.run_polling()
"""


@pytest.fixture
def run(tg, tmp_path):
    def run(source, **options):
        path = tmp_path / "bot.py"
        path.write_text(source, encoding="utf-8")
        return tg.run_bot([sys.executable, path], env={"BOT_TOKEN": tg.token}, **options)

    return run


def test_telebot(tg, run):
    with run(TELEBOT):
        alice = tg.user()
        alice.start()
        alice.expect("telebot here")
        alice.send_document(b"content", "a.txt")
        alice.expect("content")


def test_refused_request_is_explained(tg, run):
    with run(PTB):
        alice = tg.user()
        alice.send("/bad")
        with pytest.raises(StrictgramError) as failure:
            alice.expect("Price", timeout=1.5)
        assert "Telegram refused sendMessage: 400 Bad Request: can't parse entities" in str(
            failure.value
        )
    tg.expect_error("Character '.' is reserved")


def test_swallowed_error_fails_the_check(tg, run):
    with run(PTB):
        alice = tg.user()
        alice.send("/swallow")
        alice.expect("ok")
    with pytest.raises(StrictgramError, match="Unsupported start tag"):
        tg.check()
    tg.allow_error("Unsupported start tag")


def test_late_mistake_is_not_missed(tg, run):
    with run(PTB):
        alice = tg.user()
        alice.send("/late")
        alice.expect("ok")
    with pytest.raises(StrictgramError, match="message to edit not found"):
        tg.check()
    tg.allow_error("message to edit not found")


def test_crash_is_noticed_at_once(tg, run):
    begin = time.monotonic()

    def scenario():
        with run(PTB):
            alice = tg.user()
            alice.send("/crash")
            alice.expect("anything", timeout=60)

    with pytest.raises(StrictgramError) as failure:
        scenario()
    assert "the bot process exited with code 3" in str(failure.value)
    assert "about to crash" in str(failure.value)
    assert time.monotonic() - begin < 30


def test_startup_errors(tg, run):
    with pytest.raises(StrictgramError, match="ModuleNotFoundError"), run("import nothing_here"):
        pass
    with (
        pytest.raises(StrictgramError, match=r"did not call getUpdates in 0\.3 s"),
        run("import time; time.sleep(60)", startup_timeout=0.3),
    ):
        pass


def test_own_sitecustomize_still_runs(tg, run, tmp_path, monkeypatch):
    (tmp_path / "site").mkdir()
    (tmp_path / "site/sitecustomize.py").write_text("print('own sitecustomize')")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path / "site"))
    with run(TELEBOT) as bot:
        assert "own sitecustomize" in bot.output


def test_restart_keeps_the_chat(tg, run):
    alice = tg.user()
    alice.start()
    with run(TELEBOT):
        alice.expect("telebot here")
    alice.start()  # sent while the bot is down
    with run(TELEBOT):
        alice.expect("telebot here")


def test_coroutine(tg):
    from aiogram import Bot, Dispatcher
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer

    replies = {"question": "patched in the test"}

    async def main():
        dp = Dispatcher()

        @dp.message()
        async def answer(message):
            await message.answer(replies[message.text])

        session = AiohttpSession(api=TelegramAPIServer.from_base(tg.url))
        await dp.start_polling(Bot(tg.token, session=session), handle_signals=False)

    with tg.run_bot(main):
        alice = tg.user()
        alice.send("question")
        alice.expect("patched in the test")


def test_coroutine_that_fails(tg):
    async def main():
        await asyncio.sleep(0)
        raise ValueError("no config")

    with pytest.raises(StrictgramError, match="ValueError: no config"), tg.run_bot(main):
        pass
