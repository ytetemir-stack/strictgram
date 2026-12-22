"""A bot with two mistakes that a permissive fake does not notice. See test_demo.py."""

import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

KEYBOARD = InlineKeyboardMarkup([[InlineKeyboardButton("Refresh", callback_data="refresh")]])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Balance: 0 ₸", reply_markup=KEYBOARD)
    # Mistake 1: the name is not escaped.
    await update.message.reply_html(f"Welcome, <b>{update.effective_user.first_name}</b>!")


async def refresh(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.callback_query.answer("Updated")
    # Mistake 2: nothing has changed, and Telegram refuses such an edit.
    await update.callback_query.edit_message_text("Balance: 0 ₸", reply_markup=KEYBOARD)


async def ignore_errors(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Many bots have a handler like this, and it hides the mistakes above."""


app = Application.builder().token(os.environ["BOT_TOKEN"]).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(CallbackQueryHandler(refresh, pattern="^refresh$"))
app.add_error_handler(ignore_errors)
app.run_polling()
