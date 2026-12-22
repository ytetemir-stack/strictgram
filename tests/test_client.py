"""What a test can do as a user, and how failures are explained."""

from __future__ import annotations

import re

import pytest

from strictgram import FakeTelegram, StrictgramError

BUTTON = {
    "inline_keyboard": [
        [{"text": "Yes", "callback_data": "y"}, {"text": "Site", "url": "https://a.kz"}]
    ]
}


def test_messages_are_snapshots(api, alice):
    api("sendMessage", chat_id=alice.id, text="one", reply_markup=BUTTON)
    message = alice.expect("one")
    api("editMessageText", chat_id=alice.id, message_id=message.id, text="two")
    assert message.text == "one"
    assert message.refresh().text == "two"
    assert alice.expect_edit("two", of=message).labels == []
    api("deleteMessage", chat_id=alice.id, message_id=message.id)
    alice.expect_deleted(message)
    assert message.deleted
    with pytest.raises(StrictgramError, match="was deleted"):
        message.press("Yes")


def test_expect_continues_after_the_previous_match(api, alice):
    for text in ("a1", "b", "a2"):
        api("sendMessage", chat_id=alice.id, text=text)
    assert alice.expect("a").text == "a1"
    assert alice.expect(re.compile(r"^a\d$")).text == "a2"
    alice.expect_silence(0.05)
    api("sendMessage", chat_id=alice.id, text="late")
    with pytest.raises(StrictgramError, match=r"expected silence(.|\n)*'late'"):
        alice.expect_silence(0.05)


def test_formats_use_utf16(api, alice):
    text = '🥛🥛 <a href="kz.com">link</a> <pre><code class="language-py">x</code></pre> /help'
    api("sendMessage", chat_id=alice.id, text=text, parse_mode="HTML")
    link, code, command = alice.expect().formats
    assert (link.type, link.text, link.url) == ("text_link", "link", "http://kz.com/")
    assert (code.type, code.text, code.language) == ("pre", "x", "py")
    assert (command.type, command.text) == ("bot_command", "/help")


def test_press(tg, api, alice):
    api("sendMessage", chat_id=alice.id, text="Sure?", reply_markup=BUTTON)
    press = alice.press("Yes")
    query = api("getUpdates")[0]["callback_query"]
    assert query["data"] == "y"
    assert query["message"]["text"] == "Sure?"
    api("answerCallbackQuery", callback_query_id=query["id"], text="ok", show_alert=True)
    assert press.answer().text == "ok"
    assert alice.expect_answer("ok").show_alert
    with pytest.raises(StrictgramError, match="does not send anything to the bot, it is a 'url'"):
        alice.press("Site")
    with pytest.raises(StrictgramError, match=r"can't find the button 'No'(.|\n)*'Yes', 'Site'"):
        alice.press("No", timeout=0.05)


def test_reply_keyboard(api, alice):
    rows = [["Menu", {"text": "Phone", "request_contact": True}]]
    markup = {"keyboard": rows, "one_time_keyboard": True}
    api("sendMessage", chat_id=alice.id, text="a", reply_markup=markup)
    assert alice.keyboard == [["Menu", "Phone"]]
    assert alice.press("Phone").raw["contact"]["user_id"] == alice.id
    assert alice.keyboard == []
    markup["one_time_keyboard"] = False
    api("sendMessage", chat_id=alice.id, text="a", reply_markup=markup)
    assert alice.press("Menu").text == "Menu"
    api("sendMessage", chat_id=alice.id, text="a", reply_markup={"remove_keyboard": True})
    assert alice.keyboard == []


def test_user_messages(api, alice):
    first = alice.send("/start@strict_test_bot now")
    alice.send("answer", reply_to=first)
    alice.edit(first, "edited #tag")
    alice.send_location(51.1, 71.4)
    alice.send_album([b"GIF89a\x01\x00\x01\x00"] * 2, caption="trip")
    updates = api("getUpdates")
    assert updates[0]["message"]["entities"][0] == {
        "type": "bot_command",
        "offset": 0,
        "length": 22,
    }
    assert updates[1]["message"]["reply_to_message"]["message_id"] == first.id
    assert updates[2]["edited_message"]["entities"][0]["type"] == "hashtag"
    assert updates[3]["message"]["location"]["latitude"] == 51.1
    album = [update["message"] for update in updates[4:]]
    assert [item.get("caption") for item in album] == ["trip", None]
    assert album[0]["media_group_id"] == album[1]["media_group_id"]
    assert not any(key.startswith("_") for update in updates for key in update.get("message", {}))


def test_failure_explains_what_happened(api, alice):
    alice.send("/start")
    api("sendMessage", chat_id=alice.id, text="Hello", reply_markup=BUTTON)
    with pytest.raises(StrictgramError) as failure:
        alice.expect("Welcome", timeout=0.05)
    assert str(failure.value).splitlines() == [
        "Alice did not get a message with 'Welcome' in 0.05 s",
        "Since the last action of the user:",
        "  user sent '/start'",
        "  bot sent 2: 'Hello' [['Yes', 'Site']]",
    ]


def test_check_reports_hidden_errors(api, tg, alice):
    api("sendMessage", chat_id=alice.id, text="Done.", parse_mode="MarkdownV2")
    api("sendMessage", chat_id=alice.id, text="Sure?", reply_markup=BUTTON)
    alice.press("Yes")
    with pytest.raises(StrictgramError) as failure:
        tg.check()
    assert "sendMessage(text='Done.', parse_mode='MarkdownV2'): 400 Bad Request" in str(
        failure.value
    )
    assert "never answered the button 'Yes'" in str(failure.value)
    tg.expect_error("Character '.' is reserved")
    tg.state.callbacks.clear()


def test_expect_error_timeout(tg):
    with pytest.raises(StrictgramError, match="did not refuse anything"):
        tg.expect_error("nope", timeout=0.05)


def test_context_manager_checks():
    fake = FakeTelegram()
    fake.state.problem("something odd")
    with pytest.raises(StrictgramError, match="something odd"), fake:
        pass


def test_forward_and_copy(api, alice):
    message = alice.send_photo(caption="cup")
    ids = {"chat_id": alice.id, "from_chat_id": alice.id, "message_id": message.id}
    forwarded = api("forwardMessage", **ids)
    assert forwarded["forward_origin"]["sender_user"]["id"] == alice.id
    api("copyMessage", **ids, caption="new")
    alice.expect("cup")
    copied = alice.expect("new")
    assert copied.file.data == message.file.data
    assert "forward_origin" not in copied.raw


def test_dice_and_url_photo(tg, api, alice):
    tg.roll_dice(6)
    assert api("sendDice", chat_id=alice.id)["dice"]["value"] == 6
    tg.serve_url("https://a.kz/cup.gif?x=1", b"GIF89a\x02\x00\x03\x00")
    sent = api("sendPhoto", chat_id=alice.id, photo="https://a.kz/cup.gif?x=1")
    assert (sent["photo"][-1]["width"], sent["photo"][-1]["height"]) == (2, 3)
    assert alice.expect(kind="photo").file.name == "cup.gif"
    assert len(tg.calls("sendphoto")) == 1


def test_report(tg, api, alice, tmp_path):
    tg.allow_error("")
    text = '<b>A&amp;B</b> <a href="https://a.kz/?a=1">x</a>'
    api("sendMessage", chat_id=alice.id, text=text, parse_mode="HTML", reply_markup=BUTTON)
    api("sendMessage", chat_id=alice.id, text="<script>", parse_mode="HTML")
    alice.send_photo()
    page = tg.save_report(tmp_path / "a/report.html", "t <1>").read_text(encoding="utf-8")
    assert "<b>A&amp;B</b>" in page
    assert "<script>" not in page
    assert "Unsupported start tag" in page
    assert 'src="data:image/png;base64,' in page
    assert "<span>Yes</span>" in page
