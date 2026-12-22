"""A small coffee shop on python-telegram-bot. It knows nothing about strictgram."""

import html
import logging
import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

MENU = {"espresso": ("Espresso", 700), "latte": ("Latte", 1200), "raf": ("Raf & honey", 1500)}


def menu_keyboard(cart: dict[str, int]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{name}, {price} ₸", callback_data=f"add:{key}")]
        for key, (name, price) in MENU.items()
    ]
    if cart:
        rows.append(
            [
                InlineKeyboardButton("Clear", callback_data="clear"),
                InlineKeyboardButton("Checkout", callback_data="checkout"),
            ]
        )
    return InlineKeyboardMarkup(rows)


def cart_text(cart: dict[str, int]) -> str:
    if not cart:
        return "Choose your coffee:"
    lines = [
        f"{html.escape(MENU[key][0])} × {count} = {MENU[key][1] * count} ₸"
        for key, count in cart.items()
    ]
    total = sum(MENU[key][1] * count for key, count in cart.items())
    return "\n".join([*lines, f"<b>Total: {total} ₸</b>"])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["cart"] = {}
    name = html.escape(update.effective_user.first_name)
    await update.message.reply_html(f"Hi, <b>{name}</b>!")
    await update.message.reply_text(cart_text({}), reply_markup=menu_keyboard({}))


async def add(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cart = context.user_data.setdefault("cart", {})
    key = update.callback_query.data.partition(":")[2]
    cart[key] = cart.get(key, 0) + 1
    await update.callback_query.answer(f"{MENU[key][0]} added")
    await update.callback_query.edit_message_text(
        cart_text(cart), parse_mode="HTML", reply_markup=menu_keyboard(cart)
    )


async def clear(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["cart"] = {}
    await update.callback_query.answer()
    await update.callback_query.edit_message_text(cart_text({}), reply_markup=menu_keyboard({}))


async def checkout(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    cart = context.user_data.pop("cart", {})
    await update.callback_query.answer()
    await update.callback_query.edit_message_reply_markup(None)
    receipt = "\n".join(f"{MENU[key][0]};{count}" for key, count in cart.items())
    await update.effective_chat.send_document(
        receipt.encode(), filename="receipt.csv", caption="Your receipt"
    )


async def picture(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    photo = update.message.photo[-1]
    file = await photo.get_file()
    data = await file.download_as_bytearray()
    await update.message.reply_text(
        f"Nice cup! {photo.width}×{photo.height}, {len(data)} bytes", do_quote=True
    )


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    app = Application.builder().token(os.environ["BOT_TOKEN"]).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(add, pattern=r"^add:"))
    app.add_handler(CallbackQueryHandler(clear, pattern=r"^clear$"))
    app.add_handler(CallbackQueryHandler(checkout, pattern=r"^checkout$"))
    app.add_handler(MessageHandler(filters.PHOTO, picture))
    app.run_polling()


if __name__ == "__main__":
    main()
