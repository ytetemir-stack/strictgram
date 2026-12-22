"""A notes bot on aiogram: a dialog, a reply keyboard and files."""

import asyncio
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

dp = Dispatcher()
notes: dict[int, list[str]] = {}

KEYBOARD = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="New note"), KeyboardButton(text="Export")],
        [KeyboardButton(text="Share my phone", request_contact=True)],
    ],
    resize_keyboard=True,
)


class NewNote(StatesGroup):
    text = State()


@dp.message(CommandStart())
async def start(message: Message) -> None:
    await message.answer("I keep your notes\\.", parse_mode="MarkdownV2", reply_markup=KEYBOARD)


@dp.message(F.text == "New note")
async def new_note(message: Message, state: FSMContext) -> None:
    await state.set_state(NewNote.text)
    await message.answer("Send me the text")


@dp.message(NewNote.text, F.text)
async def save_note(message: Message, state: FSMContext) -> None:
    items = notes.setdefault(message.from_user.id, [])
    items.append(message.text)
    await state.clear()
    button = InlineKeyboardButton(text="Delete", callback_data=f"delete:{len(items) - 1}")
    await message.answer("Saved", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]))


@dp.callback_query(F.data.startswith("delete:"))
async def delete_note(query: CallbackQuery) -> None:
    notes[query.from_user.id][int(query.data.partition(":")[2])] = ""
    await query.message.delete()
    await query.answer("The note is gone", show_alert=True)


@dp.message(F.text == "Export")
async def export(message: Message) -> None:
    text = "\n".join(filter(None, notes.get(message.from_user.id, [])))
    if not text:
        await message.answer("There are no notes yet")
        return
    await message.answer_document(BufferedInputFile(text.encode(), "заметки.txt"))


@dp.message(F.document)
async def import_notes(message: Message, bot: Bot) -> None:
    data = await bot.download(message.document)
    lines = data.read().decode().splitlines()
    notes.setdefault(message.from_user.id, []).extend(lines)
    await message.reply(f"Imported {len(lines)} notes from {message.document.file_name}")


@dp.message(F.contact)
async def contact(message: Message) -> None:
    await message.answer(f"I will call {message.contact.phone_number}")


@dp.message(Command("help"))
async def show_help(message: Message) -> None:
    await message.answer("Press a button below")


async def main() -> None:
    await dp.start_polling(Bot(os.environ["BOT_TOKEN"]))


if __name__ == "__main__":
    asyncio.run(main())
