"""Bot libraries accept every response of the fake server.

aiogram validates responses with pydantic, so a missing or misnamed field fails here.
"""

from __future__ import annotations

import asyncio

import pytest
from aiogram import Bot as AiogramBot
from aiogram import types
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from telegram import Bot as PtbBot
from telegram import InputMediaPhoto

from strictgram import supported_methods
from strictgram.client import PIXEL


async def use_aiogram(tg, alice):
    """Call every supported method and return the names of those called."""
    session = AiohttpSession(api=TelegramAPIServer.from_base(tg.url))
    file = types.BufferedInputFile(b"data", "file.bin")
    photo = types.BufferedInputFile(PIXEL, "photo.png")
    chat = alice.id
    async with AiogramBot(tg.token, session=session) as bot:
        await bot.delete_webhook()
        await bot.set_webhook("")
        await bot.get_webhook_info()
        await bot.get_me()
        text = await bot.send_message(chat, "<b>hi</b> /start", parse_mode="HTML")
        assert [item.type for item in text.entities] == ["bold", "bot_command"]
        sent = await bot.send_photo(chat, photo, caption="a")
        assert sent.photo[-1].width == 2
        await bot.send_document(chat, file)
        await bot.send_audio(chat, file, title="Song")
        await bot.send_voice(chat, file)
        await bot.send_video(chat, file)
        await bot.send_animation(chat, file)
        await bot.send_video_note(chat, file)
        await bot.send_sticker(chat, file)
        await bot.send_media_group(
            chat, [types.InputMediaPhoto(media=photo), types.InputMediaVideo(media=file)]
        )
        await bot.send_location(chat, 1.5, 2.5)
        await bot.send_contact(chat, "+1", "Bob")
        await bot.send_dice(chat)
        await bot.send_chat_action(chat, "typing")
        await bot.edit_message_text("new", chat_id=chat, message_id=text.message_id)
        await bot.edit_message_caption(chat_id=chat, message_id=sent.message_id, caption="b")
        media = types.InputMediaDocument(media=file, caption="c")
        await bot.edit_message_media(media, chat_id=chat, message_id=sent.message_id)
        button = types.InlineKeyboardButton(text="x", callback_data="1")
        markup = types.InlineKeyboardMarkup(inline_keyboard=[[button]])
        await bot.edit_message_reply_markup(
            chat_id=chat, message_id=text.message_id, reply_markup=markup
        )
        await bot.forward_message(chat, chat, text.message_id)
        await bot.forward_messages(chat, chat, [text.message_id])
        await bot.copy_message(chat, chat, text.message_id)
        await bot.copy_messages(chat, chat, [text.message_id])
        await bot.pin_chat_message(chat, text.message_id)
        await bot.unpin_chat_message(chat)
        await bot.unpin_all_chat_messages(chat)
        await bot.set_message_reaction(chat, text.message_id, [types.ReactionTypeEmoji(emoji="👍")])
        alice.press("x")
        alice.block()
        alice.unblock()
        updates = await bot.get_updates()
        assert await bot.answer_callback_query(updates[0].callback_query.id)
        await bot.delete_message(chat, text.message_id)
        await bot.delete_messages(chat, [sent.message_id])
        found = await bot.get_file(sent.photo[-1].file_id)
        assert (await bot.download_file(found.file_path)).read() == PIXEL
        await bot.set_my_commands([types.BotCommand(command="a", description="b")])
        assert (await bot.get_my_commands())[0].command == "a"
        await bot.delete_my_commands()
        await bot.set_my_name("Name")
        assert (await bot.get_my_name()).name == "Name"
        await bot.set_my_description("Text")
        assert (await bot.get_my_description()).description == "Text"
        await bot.set_my_short_description("Short")
        assert (await bot.get_my_short_description()).short_description == "Short"
        await bot.set_chat_menu_button(chat, types.MenuButtonCommands())
        assert (await bot.get_chat_menu_button(chat)).type == "commands"
        assert (await bot.get_chat(chat)).username == "alice"
        assert (await bot.get_user_profile_photos(chat)).total_count == 0


def test_aiogram_accepts_every_method(tg, alice):
    asyncio.run(use_aiogram(tg, alice))
    called = {name for name, _ in tg.state.calls} | {"getUpdates"}
    assert set(supported_methods()) - called == set()


def test_python_telegram_bot(tg, alice):
    async def main():
        async with PtbBot(tg.token, base_url=tg.base_url, base_file_url=tg.base_file_url) as bot:
            await bot.send_message(alice.id, "*hi*", parse_mode="MarkdownV2")
            sent = await bot.send_document(alice.id, b"data", filename="отчёт.txt")
            file = await sent.document.get_file()
            assert await file.download_as_bytearray() == b"data"
            await bot.send_media_group(alice.id, [InputMediaPhoto(PIXEL), InputMediaPhoto(PIXEL)])
            alice.send("hello")
            (update,) = await bot.get_updates()
            assert update.message.text == "hello"
            assert (await bot.get_chat(alice.id)).first_name == "Alice"

    asyncio.run(main())
    assert alice.expect().formats[0].type == "bold"
    assert alice.expect(kind="document").file.name == "отчёт.txt"


@pytest.mark.parametrize("name", supported_methods())
def test_method_names_are_real(name):
    assert name in PtbBot.__dict__
