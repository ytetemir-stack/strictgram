"""Requests that Telegram refuses, and the exact words it uses."""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.usefixtures("lenient")


def inline(*buttons):
    return {"inline_keyboard": [list(buttons)]}


@pytest.mark.parametrize(
    ("params", "error"),
    [
        ({"text": ""}, "message text is empty"),
        ({}, "message text is empty"),
        ({"text": " \n "}, "text must be non-empty"),
        ({"text": "\u200b"}, "text must be non-empty"),
        ({"text": "a" * 4097}, "message is too long"),
        ({"text": "a" * 40000}, "text is too long"),
        ({"text": "a", "parse_mode": "HTMLL"}, "unsupported parse_mode"),
        (
            {"text": "1 < 2", "parse_mode": "HTML"},
            'can\'t parse entities: Unsupported start tag "" at byte offset 2',
        ),
        (
            {"text": "<b>Tom</i>", "parse_mode": "HTML"},
            "can't parse entities: Unmatched end tag at byte offset 6, "
            'expected "</b>", found "</i>"',
        ),
        (
            {"text": "a<br>b", "parse_mode": "HTML"},
            'can\'t parse entities: Unsupported start tag "br" at byte offset 1',
        ),
        (
            {"text": "Done.", "parse_mode": "MarkdownV2"},
            "can't parse entities: Character '.' is reserved and must be escaped with the "
            "preceding '\\'",
        ),
        (
            {"text": "snake_case", "parse_mode": "Markdown"},
            "can't parse entities: Can't find end of the entity starting at byte offset 5",
        ),
        (
            {"text": "a", "reply_markup": inline({"text": "x", "callback_data": "я" * 33})},
            "BUTTON_DATA_INVALID",
        ),
        (
            {"text": "a", "reply_markup": inline({"text": "x"})},
            "can't parse InlineKeyboardButton: Text buttons are not allowed in the inline keyboard",
        ),
        (
            {"text": "a", "reply_markup": inline({"text": "x", "url": "localhost"})},
            "inline keyboard button URL 'localhost' is invalid: Wrong HTTP URL",
        ),
        (
            {"text": "a", "reply_markup": inline({"text": "x", "web_app": {"url": "http://a.kz"}})},
            "inline keyboard button Web App URL 'http://a.kz' is invalid: "
            "Only HTTPS links are allowed",
        ),
        ({"text": "a", "reply_markup": "{"}, "can't parse reply keyboard markup JSON object"),
        ({"text": "a", "reply_markup": "[]"}, "object expected as reply markup"),
        ({"text": "a", "reply_to_message_id": 999}, "message to be replied not found"),
        ({"text": "a", "reply_parameters": {"message_id": 999}}, "message to be replied not found"),
        ({"text": "a", "chat_id": ""}, "chat_id is empty"),
        ({"text": "a", "chat_id": 1}, "chat not found"),
        ({"text": "a", "chat_id": "@alice"}, "chat not found"),
    ],
)
def test_send_message_refused(api, alice, params, error):
    result = api("sendMessage", **{"chat_id": alice.id, **params})
    assert (result.code, result.text) == (400, f"Bad Request: {error}")
    assert alice.messages == []


def test_limit_counts_characters_after_formatting(api, alice):
    text = "<b>" + "🥛" * 4096 + "</b>"
    assert len(api("sendMessage", chat_id=alice.id, text=text, parse_mode="HTML")["text"]) == 4096


def test_callback_data_of_64_bytes_is_fine(api, alice):
    markup = inline({"text": "x", "callback_data": "я" * 32})
    assert api("sendMessage", chat_id=alice.id, text="a", reply_markup=markup)["reply_markup"]


def test_text_is_trimmed(api, alice):
    # spaces inside of an entity at the start stay, as in TDLib
    sent = api("sendMessage", chat_id=alice.id, text="  <b> hi </b>\n", parse_mode="HTML")
    assert sent["text"] == " hi"
    assert sent["entities"] == [{"type": "bold", "offset": 0, "length": 3}]


def test_bot_cannot_write_first(tg, api):
    stranger = tg.user("Stranger")
    result = api("sendMessage", chat_id=stranger.id, text="a")
    assert result.code == 403
    assert result.text == "Forbidden: bot can't initiate conversation with a user"
    stranger.send("/start")
    assert api("sendMessage", chat_id=stranger.id, text="a")["text"] == "a"


def test_blocked(tg, api, alice):
    alice.block()
    result = api("sendMessage", chat_id=alice.id, text="a")
    assert (result.code, result.text) == (403, "Forbidden: bot was blocked by the user")
    alice.unblock()
    assert api("sendMessage", chat_id=alice.id, text="a")["text"] == "a"
    statuses = [
        update["my_chat_member"]["new_chat_member"]["status"] for update in api("getUpdates")
    ]
    assert statuses == ["kicked", "member"]


# --- editing ---


@pytest.fixture
def edit(api, alice):
    def edit(message, method="editMessageText", **params):
        return api(method, chat_id=alice.id, message_id=message["message_id"], **params)

    return edit


def test_edit_not_modified(api, alice, edit):
    markup = inline({"text": "x", "callback_data": "1"})
    sent = api(
        "sendMessage", chat_id=alice.id, text="<b>a</b>", parse_mode="HTML", reply_markup=markup
    )
    same = edit(sent, text="*a*", parse_mode="MarkdownV2", reply_markup=markup)
    assert same.text == (
        "Bad Request: message is not modified: specified new message content and reply markup "
        "are exactly the same as a current content and reply markup of the message"
    )
    changed = edit(sent, text="*a*", parse_mode="MarkdownV2")
    assert "reply_markup" not in changed  # an edit without reply_markup drops the keyboard
    assert changed["edit_date"]


def test_edit_refused(api, alice, edit):
    keyboard = {"keyboard": [["Menu"]]}
    with_keyboard = api("sendMessage", chat_id=alice.id, text="a", reply_markup=keyboard)
    assert edit(with_keyboard, text="b").text == "Bad Request: message can't be edited"
    without = api("sendMessage", chat_id=alice.id, text="a")
    result = edit(without, text="b", reply_markup=keyboard)
    assert result.text == "Bad Request: inline keyboard expected"
    own = alice.send("mine")
    assert edit(own.raw, text="b").text == "Bad Request: message can't be edited"
    assert edit({"message_id": 999}, text="b").text == "Bad Request: message to edit not found"
    dice = api("sendDice", chat_id=alice.id)
    text = edit(dice, text="b").text
    assert text == "Bad Request: there is no text in the message to edit"
    caption = edit(without, "editMessageCaption", caption="b").text
    assert caption == "Bad Request: there is no caption in the message to edit"


def test_delete(api, alice, edit):
    sent = api("sendMessage", chat_id=alice.id, text="a")
    assert edit(sent, "deleteMessage") is True
    assert edit(sent, "deleteMessage").text == "Bad Request: message to delete not found"
    assert edit(sent, text="b").text == "Bad Request: message to edit not found"
    assert api("deleteMessages", chat_id=alice.id, message_ids=[sent["message_id"], 999]) is True


# --- other methods ---


def test_callback_query(api):
    result = api("answerCallbackQuery", callback_query_id="1")
    assert result.text == (
        "Bad Request: query is too old and response timeout expired or query ID is invalid"
    )


def test_media(tg, api, alice):
    def refuse(method, **params):
        return api(method, chat_id=alice.id, **params).text

    assert refuse("sendPhoto") == "Bad Request: there is no photo in the request"
    assert refuse("sendPhoto", photo="nonsense").startswith("Bad Request: wrong remote file id")
    voice = alice.send_voice(b"x").file.file_id
    assert (
        refuse("sendPhoto", photo=voice) == "Bad Request: can't use file of type VoiceNote as Photo"
    )
    assert refuse("sendVoice", voice=voice, caption="a" * 1025) == (
        "Bad Request: message caption is too long"
    )
    url = "https://example.com/cat.png"
    assert refuse("sendPhoto", photo=url) == "Bad Request: failed to get HTTP URL content"
    assert "tg.serve_url" in tg.state.problems.pop()
    tg.serve_url(url, b"not an image")
    assert refuse("sendPhoto", photo=url) == "Bad Request: IMAGE_PROCESS_FAILED"


def test_album(api, alice):
    photo = alice.send_photo().file.file_id
    document = alice.send_document(b"x", "a.txt").file.file_id
    photos = [{"type": "photo", "media": photo}] * 11

    def send(media):
        return api("sendMediaGroup", chat_id=alice.id, media=media)

    assert send(photos).text == "Bad Request: too many messages to send as an album"
    assert send([]).text == "Bad Request: there are no messages to send"
    mixed = [photos[0], {"type": "document", "media": document}]
    assert send(mixed).text == "Bad Request: document can't be mixed with other media types"
    sent = send(photos[:3])
    assert len({message["media_group_id"] for message in sent}) == 1


def test_get_file(tg, api, alice):
    assert api("getFile").text == "Bad Request: file_id not specified"
    big = alice.send_document(bytes((20 << 20) + 1), "big.bin")
    result = api("getFile", file_id=big.file.file_id)
    assert result.text == "Bad Request: file is too big"


def test_commands(api):
    def command(name, description="text"):
        return api("setMyCommands", commands=[{"command": name, "description": description}])

    assert command("Start").text == "Bad Request: BOT_COMMAND_INVALID"
    assert command("start", "").text == "Bad Request: BOT_COMMAND_DESCRIPTION_INVALID"
    assert command("start") is True
    assert api("getMyCommands") == [{"command": "start", "description": "text"}]
    assert api("getMyCommands", language_code="ru") == []


def test_chat_action_and_reaction(api, alice):
    assert api("sendChatAction", chat_id=alice.id, action="sleeping").text == (
        "Bad Request: wrong parameter action in request"
    )
    message = alice.send("hi")

    def react(emoji):
        reaction = [{"type": "emoji", "emoji": emoji}]
        return api("setMessageReaction", chat_id=alice.id, message_id=message.id, reaction=reaction)

    assert react("🥛").text == "Bad Request: REACTION_INVALID"
    assert react("👍") is True
    alice.expect_reaction("👍")


def test_token_and_unknown_methods(api):
    assert api("getMe", token="1:wrong").text == "Unauthorized"
    assert api("getMe", token="nonsense").text == "Unauthorized: invalid token specified"
    result = api("sendInvoice")
    assert (result.code, result.text) == (501, "strictgram does not support the method sendInvoice")
    assert api("GETME")["is_bot"] is True


# --- updates ---


def test_updates(tg, api, alice):
    for text in "abc":
        alice.send(text)
    updates = api("getUpdates", limit=2)
    assert [update["message"]["text"] for update in updates] == ["a", "b"]
    rest = api("getUpdates", offset=updates[-1]["update_id"] + 1)
    assert [update["message"]["text"] for update in rest] == ["c"]
    alice.send("d")
    assert len(api("getUpdates", offset=-1)) == 1
    api("deleteWebhook", drop_pending_updates=True)
    assert api("getWebhookInfo")["pending_update_count"] == 0


def test_allowed_updates(tg, api, alice):
    api("getUpdates", allowed_updates=json.dumps(["message"]))
    button = {"text": "x", "callback_data": "1"}
    api("sendMessage", chat_id=alice.id, text="a", reply_markup=inline(button))
    alice.press("x")
    assert api("getUpdates") == []
    assert "allowed_updates=['message']" in tg.state.problems.pop()
    tg.state.callbacks.clear()


def test_injected_errors(tg, api, alice):
    tg.flood("sendMessage", retry_after=7)
    result = api("sendMessage", chat_id=alice.id, text="a")
    assert (result.code, result.retry_after) == (429, 7)
    assert result.text == "Too Many Requests: retry after 7"
    assert api("sendMessage", chat_id=alice.id, text="a")["text"] == "a"
    tg.fail_next("*", 502, "Bad Gateway")
    assert api("getMe").code == 502
    assert tg.errors == []
