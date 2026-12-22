"""Bot API methods with the checks the real server makes.

Error texts come from the sources of tdlib/telegram-bot-api and tdlib/td. A few rules
live on Telegram's closed servers; docs/RULES.md lists where every rule comes from.
"""

from __future__ import annotations

import copy
import json
import re
import time
from collections.abc import Callable
from functools import partial
from typing import Any

from . import entities as ent
from . import links, media
from .errors import ApiError, bad_request
from .state import Json, Person, State

MAX_TEXT = 4096
MAX_CAPTION = 1024
MAX_CALLBACK_DATA = 64

_REACTIONS = (
    "👍 👎 ❤ 🔥 🥰 👏 😁 🤔 🤯 😱 🤬 😢 🎉 🤩 🤮 💩 🙏 👌 🕊 🤡 🥱 🥴 😍 🐳 ❤️‍🔥 🌚 🌭 💯 🤣 ⚡ "
    "🍌 🏆 💔 🤨 😐 🍓 🍾 💋 🖕 😈 😴 😭 🤓 👻 👨‍💻 👀 🎃 🙈 😇 😨 🤝 ✍ 🤗 🫡 🎅 🎄 ☃ 💅 🤪 🗿 "
    "🆒 💘 🙉 🦄 😘 💊 🙊 😎 👾 🤷‍♂️ 🤷 🤷‍♀️ 😡"
)
REACTIONS = frozenset(_REACTIONS.split())
_ACTIONS = (
    "cancel typing record_video upload_video record_audio record_voice upload_audio "
    "upload_voice upload_photo upload_document choose_sticker pick_up_location "
    "find_location record_video_note upload_video_note"
)
ACTIONS = frozenset(_ACTIONS.split())
DICE = {"🎲": 6, "🎯": 6, "🎳": 6, "🏀": 5, "⚽": 5, "⚽️": 5, "🎰": 64}
MEDIA_FIELDS = ("animation", *(kind for kind in media.KINDS if kind != "animation"))


class Unsupported(ApiError):
    """A real method or option that strictgram does not implement."""

    def __init__(self, what: str) -> None:
        super().__init__(501, f"strictgram does not support {what}")


class Params:
    """Parameters of a request. As on the real server, every value is a string."""

    def __init__(self, values: dict[str, str], files: dict[str, tuple[str, str, bytes]]) -> None:
        self.values = values
        self.files = files

    def text(self, name: str) -> str:
        return self.values.get(name, "")

    def number(self, name: str, default: int = 0) -> int:
        # The server ignores garbage after the number and reads garbage as zero.
        value = self.text(name)
        if not value:
            return default
        match = re.match(r"-?[0-9]+", value)
        return int(match.group()) if match else 0

    def flag(self, name: str) -> bool:
        return self.text(name).strip().lower() in ("true", "yes", "1")

    def json(self, name: str, error: str) -> Any:
        try:
            return json.loads(self.text(name))
        except ValueError:
            raise bad_request(error) from None


Handler = Callable[["Methods", Params], Any]


class Methods:
    """Implements the methods. Every public method here is a Bot API method."""

    def __init__(self, state: State) -> None:
        self._state = state

    def _call(self, name: str, params: Params) -> Any:
        """Run a method by its case-insensitive name."""
        handler = _HANDLERS.get(name.lower())
        if handler is None:
            raise Unsupported(f"the method {name}")
        return handler(self, params)

    # --- shared checks ---

    def _writable_chat(self, params: Params) -> Person:
        person = self._chat(params.text("chat_id"))
        if not person.started:
            raise ApiError(403, "Forbidden: bot can't initiate conversation with a user")
        if person.blocked:
            raise ApiError(403, "Forbidden: bot was blocked by the user")
        return person

    def _chat(self, chat_id: str) -> Person:
        if not chat_id:
            raise bad_request("chat_id is empty")
        person = None
        if re.fullmatch(r"-?[0-9]+", chat_id):
            person = self._state.people.get(int(chat_id))
        if person is None:
            raise bad_request("chat not found")
        return person

    def _message(self, person: Person, message_id: int, what: str) -> Json:
        message = self._state.messages.get((person.id, message_id))
        if message is None:
            raise bad_request(f"{what} not found")
        return message

    def _user(self, user_id: int) -> Json | None:
        if user_id == self._state.bot["id"]:
            return self._state.bot
        person = self._state.people.get(user_id)
        return person.api() if person else None

    @staticmethod
    def _parse_text(text: str, mode: str, items: Any) -> tuple[str, list[ent.Entity]]:
        """The first stage of text processing, done before the chat is checked."""
        if len(text.encode()) > 1 << 15:
            raise bad_request("Text is too long")
        mode = mode.lower()
        try:
            if text and mode and mode != "none":
                parsers = {
                    "html": ent.parse_html,
                    "markdown": ent.parse_markdown,
                    "markdownv2": ent.parse_markdown_v2,
                }
                if mode not in parsers:
                    raise bad_request("Unsupported parse_mode")
                return parsers[mode](text)
        except ent.ParseError as error:
            raise bad_request(f"Can't parse entities: {error}") from None
        try:
            return text, ent.from_api(items) if isinstance(items, list) else []
        except ent.ParseError as error:
            raise bad_request(str(error)) from None

    @staticmethod
    def _finish_text(
        parsed: tuple[str, list[ent.Entity]], *, caption: bool = False
    ) -> tuple[str, list[ent.Entity]]:
        """The second stage: clean the text and check its length."""
        try:
            text, entities = ent.fix_formatted_text(*parsed, allow_empty=caption)
        except ent.ParseError as error:
            raise bad_request(str(error)) from None
        # The limits count characters after formatting is removed, not UTF-16 units.
        if len(text) > (MAX_CAPTION if caption else MAX_TEXT):
            raise bad_request("Message caption is too long" if caption else "Message is too long")
        return text, entities

    def _text_fields(
        self, parsed: tuple[str, list[ent.Entity]], name: str = "text"
    ) -> dict[str, Any]:
        text, entities = self._finish_text(parsed, caption=name == "caption")
        fields: dict[str, Any] = {name: text} if text else {}
        items = ent.to_api(entities, self._user)
        if items:
            fields["entities" if name == "text" else "caption_entities"] = items
        return fields

    def _param_text(self, params: Params) -> tuple[str, list[ent.Entity]]:
        if not params.text("text"):
            raise bad_request("Message text is empty")
        return self._parse_text(
            params.text("text"), params.text("parse_mode"), _json_or_none(params.text("entities"))
        )

    def _param_caption(self, params: Params) -> tuple[str, list[ent.Entity]]:
        return self._parse_text(
            params.text("caption"),
            params.text("parse_mode"),
            _json_or_none(params.text("caption_entities")),
        )

    # --- keyboards ---

    def _param_markup(self, params: Params) -> Json | None:
        """Parse reply_markup into {"inline_keyboard": ...}, {"keyboard": ...} and so on."""
        if not params.text("reply_markup"):
            return None
        markup = params.json("reply_markup", "Can't parse reply keyboard markup JSON object")
        if not isinstance(markup, dict):
            raise bad_request("Object expected as reply markup")
        for field in ("keyboard", "inline_keyboard"):
            rows = markup.get(field)
            if rows is None:
                continue
            if not isinstance(rows, list):
                raise bad_request(f'Field "{field}" must be of type Array')
            name = "KeyboardButton" if field == "keyboard" else "InlineKeyboardButton"
            for row in rows:
                if not isinstance(row, list):
                    raise bad_request(f"Expected an Array of {name}")
                for index, button in enumerate(row):
                    if field == "keyboard" and isinstance(button, str):
                        row[index] = {"text": button}
                        continue
                    if not isinstance(button, dict):
                        kinds = "a String or an Object" if field == "keyboard" else "an Object"
                        raise bad_request(f"Can't parse {name}: {name} must be {kinds}")
                    if "text" not in button:
                        raise bad_request(f"Can't parse {name}: Can't find field \"text\"")
                    if field == "inline_keyboard" and not _has_action(button):
                        raise bad_request(
                            f"Can't parse {name}: Text buttons are not allowed in the "
                            "inline keyboard"
                        )
        if markup.get("keyboard"):
            return {**markup, "inline_keyboard": None}
        if markup.get("inline_keyboard"):
            return {"inline_keyboard": markup["inline_keyboard"]}
        if markup.get("remove_keyboard") or markup.get("hide_keyboard"):
            return {"remove_keyboard": True}
        if markup.get("force_reply"):
            return {"force_reply": True}
        return None

    @staticmethod
    def _inline_keyboard(markup: Json | None, *, editing: bool = False) -> Json | None:
        """Validate an inline keyboard; other kinds of markup give None."""
        if markup is None:
            return None
        rows = markup.get("inline_keyboard")
        if not rows:
            if editing:
                raise bad_request("Inline keyboard expected")
            return None
        result = []
        for row in rows:
            buttons = []
            for source in row:
                if not source["text"] and not source.get("icon_custom_emoji_id"):
                    continue  # TDLib silently drops buttons without a label
                button = {key: value for key, value in source.items() if value is not None}
                if button.get("url"):
                    if not links.link_user_id(button["url"]):
                        button["url"] = _button_link("URL", button["url"])
                elif button.get("callback_data"):
                    if len(button["callback_data"].encode()) > MAX_CALLBACK_DATA:
                        raise bad_request("BUTTON_DATA_INVALID")
                elif "web_app" in button:
                    url = _button_link("Web App URL", button["web_app"].get("url", ""), https=True)
                    button["web_app"] = {"url": url}
                buttons.append(button)
            if buttons:
                result.append(buttons)
        return {"inline_keyboard": result} if result else None

    def _show_reply_keyboard(self, person: Person, markup: Json | None) -> None:
        if markup and markup.get("keyboard"):
            person.keyboard = copy.deepcopy(markup["keyboard"])
            person.keyboard_once = bool(markup.get("one_time_keyboard"))
        elif markup and markup.get("remove_keyboard"):
            person.keyboard = None

    # --- sending ---

    def _reply_target(self, params: Params, person: Person) -> Json | None:
        if params.text("reply_parameters"):
            options = params.json("reply_parameters", "Can't parse reply parameters JSON object")
            if not isinstance(options, dict):
                raise bad_request("Object expected as reply parameters")
            if options.get("chat_id") not in (None, "", person.id, str(person.id)):
                raise Unsupported("replies to messages in another chat")
            message_id = int(options.get("message_id") or 0)
            optional = bool(options.get("allow_sending_without_reply"))
        else:
            message_id = params.number("reply_to_message_id")
            optional = params.flag("allow_sending_without_reply")
        if message_id <= 0:
            return None
        message = self._state.messages.get((person.id, message_id))
        if message is None and not optional:
            raise bad_request("message to be replied not found")
        return message

    def _send(
        self,
        params: Params,
        build: Callable[[], dict[str, Any]],
        *,
        forwarded: bool = False,
    ) -> Json:
        """Check the chat, then build and store the message."""
        for name in ("business_connection_id", "message_thread_id", "receiver_user_id"):
            if params.text(name):
                raise Unsupported(f"the parameter {name}")
        markup = self._param_markup(params)
        person = self._writable_chat(params)
        target = self._reply_target(params, person)
        content = build()
        inline = self._inline_keyboard(markup)
        message: Json = {
            "message_id": self._state.new_message_id(),
            "from": self._state.bot,
            "chat": person.chat(),
            "date": int(time.time()),
        }
        if target is not None:
            message["reply_to_message"] = {
                key: value for key, value in target.items() if key != "reply_to_message"
            }
        message.update(content)
        if inline:
            message["reply_markup"] = inline
        if params.flag("protect_content"):
            message["has_protected_content"] = True
        # Kept by the server, never sent to the bot.
        message["_locked"] = forwarded or bool(markup and not markup.get("inline_keyboard"))
        self._show_reply_keyboard(person, markup)
        self._state.messages[person.id, message["message_id"]] = message
        extra = {"_markup": markup} if markup and not inline else {}
        self._state.record("message", person.id, {**message, **extra})
        return _public(message)

    def sendMessage(self, params: Params) -> Json:
        parsed = self._param_text(params)
        return self._send(params, lambda: self._text_fields(parsed))

    def _input_file(self, params: Params, value: str, field: str, kind: str) -> media.File | None:
        """Resolve an uploaded file, a file_id or a URL."""
        name = field
        if value.startswith("attach://"):
            name = value[9:]
        elif value.startswith(("http://", "https://")):
            if value not in self._state.urls:
                self._state.problem(
                    f"The bot asked Telegram to download {value}. Tests have no network: "
                    "register the file with tg.serve_url(url, data)"
                )
                raise bad_request("Failed to get HTTP URL content")
            file_name, data = self._state.urls[value]
            return self._state.add_file(kind, data, file_name)
        elif value:
            file = self._state.files.get(value)
            if file is None:
                raise bad_request(
                    "Wrong remote file identifier specified: can't unserialize it. "
                    "Wrong last symbol"
                )
            if file.kind != kind and kind != "document":
                actual, wanted = media.KINDS[file.kind][0], media.KINDS[kind][0]
                raise bad_request(f"Can't use file of type {actual} as {wanted}")
            return file
        upload = params.files.get(name)
        if upload is None:
            return None
        file_name, mime, data = upload
        if not data:
            raise bad_request("File must be non-empty")
        if kind == "photo" and len(data) > media.MAX_PHOTO:
            raise bad_request(
                f"File of size {len(data)} bytes is too big for a photo; "
                f"the maximum size is {media.MAX_PHOTO} bytes"
            )
        if mime == "application/octet-stream":
            mime = ""  # what HTTP clients send when they don't know
        return self._state.add_file(kind, data, file_name, mime)

    def _media_fields(self, file: media.File, kind: str, options: dict[str, Any]) -> Json:
        """Describe the file as the Bot API type of the given kind."""
        if kind == "photo":
            size = media.image_size(file.data)
            if size is None:
                raise bad_request("IMAGE_PROCESS_FAILED")
            width, height = size
            ratio = max(size) / max(1, min(size))
            if width + height > 10000 or ratio > 20:
                raise bad_request("PHOTO_INVALID_DIMENSIONS")
            sizes = media.photo_sizes(width, height)
            thumbnails = [self._state.add_file("photo", file.data, file.name) for _ in sizes[:-1]]
            return {
                "photo": [
                    {**item.api(), "width": width, "height": height}
                    for item, (width, height) in zip([*thumbnails, file], sizes, strict=True)
                ]
            }
        info: Json = file.api()
        if kind in ("document", "audio", "video", "animation"):
            info["file_name"] = file.name
        if kind not in ("sticker", "video_note"):
            info["mime_type"] = file.mime
        if kind in ("audio", "voice", "video", "animation", "video_note"):
            info["duration"] = int(options.get("duration") or 0)
        if kind in ("video", "animation", "sticker"):
            width, height = media.image_size(file.data) or (512, 512)
            info["width"] = int(options.get("width") or width)
            info["height"] = int(options.get("height") or height)
        if kind == "audio":
            info |= {key: options[key] for key in ("performer", "title") if options.get(key)}
        if kind == "video_note":
            info["length"] = int(options.get("length") or 240)
        if kind == "sticker":
            info |= {"type": "regular", "is_animated": False, "is_video": False}
        if kind == "animation":
            return {"animation": info, "document": {**file.api(), "file_name": file.name}}
        return {kind: info}

    def _send_media(self, params: Params, kind: str) -> Json:
        caption = ("", []) if kind in ("sticker", "video_note") else self._param_caption(params)

        def build() -> Json:
            file = self._input_file(params, params.text(kind), kind, kind)
            if file is None:
                raise bad_request(f"There is no {kind.replace('_', ' ')} in the request")
            fields = self._media_fields(file, kind, params.values)
            return fields | self._text_fields(caption, "caption")

        if not params.text(kind) and kind not in params.files:
            raise bad_request(f"There is no {kind.replace('_', ' ')} in the request")
        return self._send(params, build)

    def sendPhoto(self, params: Params) -> Json:
        return self._send_media(params, "photo")

    def sendDocument(self, params: Params) -> Json:
        return self._send_media(params, "document")

    def sendAudio(self, params: Params) -> Json:
        return self._send_media(params, "audio")

    def sendVoice(self, params: Params) -> Json:
        return self._send_media(params, "voice")

    def sendVideo(self, params: Params) -> Json:
        return self._send_media(params, "video")

    def sendAnimation(self, params: Params) -> Json:
        return self._send_media(params, "animation")

    def sendVideoNote(self, params: Params) -> Json:
        return self._send_media(params, "video_note")

    def sendSticker(self, params: Params) -> Json:
        return self._send_media(params, "sticker")

    def _input_media(self, params: Params, item: Any) -> tuple[str, Callable[[], Json]]:
        """Parse an InputMedia object. The file itself is read later."""
        if not isinstance(item, dict):
            raise bad_request("Can't parse InputMedia: expected an Object")
        kind = item.get("type", "")
        if kind not in ("photo", "video", "animation", "audio", "document"):
            raise bad_request(f'Can\'t parse InputMedia: type "{kind}" is unsupported')
        value = item.get("media") or ""
        if not value or (value.startswith("attach://") and value[9:] not in params.files):
            raise bad_request("Can't parse InputMedia: media not found")
        caption = self._parse_text(
            item.get("caption") or "", item.get("parse_mode") or "", item.get("caption_entities")
        )

        def build() -> Json:
            file = self._input_file(params, value, "", kind)
            assert file is not None
            fields = self._media_fields(file, kind, item)
            return fields | self._text_fields(caption, "caption")

        return kind, build

    def sendMediaGroup(self, params: Params) -> list[Json]:
        if not params.text("media"):
            raise bad_request('Parameter "media" is required')
        items = params.json("media", "Can't parse media JSON object")
        if not isinstance(items, list):
            raise bad_request("Expected an Array of InputMedia")
        parsed = [self._input_media(params, item) for item in items]
        self._writable_chat(params)
        if len(parsed) > 10:
            raise bad_request("Too many messages to send as an album")
        if not parsed:
            raise bad_request("There are no messages to send")
        kinds = {kind for kind, _ in parsed}
        if "animation" in kinds:
            raise bad_request("Invalid message content type")
        for kind in ("audio", "document"):
            if kind in kinds and len(kinds) > 1:
                raise bad_request(f"{kind.title()} can't be mixed with other media types")
        contents = [build() for _, build in parsed]
        if len(contents) > 1:
            group = {"media_group_id": str(10**16 + self._state.new_id())}
            contents = [content | group for content in contents]
        values = {key: value for key, value in params.values.items() if key != "reply_markup"}
        plain = Params(values, {})
        return [self._send(plain, partial(dict, content)) for content in contents]

    def sendLocation(self, params: Params) -> Json:
        for name in ("latitude", "longitude"):
            if not params.text(name):
                raise bad_request(f"{name} is empty")
        location = {name: float(params.text(name)) for name in ("latitude", "longitude")}
        return self._send(params, lambda: {"location": location})

    def sendContact(self, params: Params) -> Json:
        contact = {
            name: params.text(name)
            for name in ("phone_number", "first_name", "last_name")
            if params.text(name)
        }
        for name in ("phone_number", "first_name"):
            if name not in contact:
                raise bad_request(f'Parameter "{name}" is required')
        return self._send(params, lambda: {"contact": contact})

    def sendDice(self, params: Params) -> Json:
        emoji = params.text("emoji") or "🎲"
        if emoji not in DICE:
            raise bad_request("Unsupported dice emoji")
        value = self._state.dice.popleft() if self._state.dice else 1
        return self._send(params, lambda: {"dice": {"emoji": emoji, "value": value}})

    def sendChatAction(self, params: Params) -> bool:
        action = params.text("action").lower()
        if action not in ACTIONS:
            raise bad_request("Wrong parameter action in request")
        person = self._writable_chat(params)
        self._state.record("action", person.id, {"action": action})
        return True

    # --- forwarding ---

    def _source_messages(self, params: Params, what: str, *, many: bool) -> list[Json]:
        source = self._chat(params.text("from_chat_id"))
        if not many:
            return [self._message(source, params.number("message_id"), what)]
        # The plural methods skip messages that don't exist.
        messages = self._state.messages
        found = [(source.id, item) for item in _message_ids(params)]
        if not any(key in messages for key in found):
            raise bad_request("There are no messages to forward")
        return [messages[key] for key in found if key in messages]

    def _forward(self, params: Params, message: Json) -> Json:
        if message.get("has_protected_content"):
            raise bad_request("The message can't be forwarded")
        origin = message.get("forward_origin") or {
            "type": "user",
            "sender_user": message["from"],
            "date": message["date"],
        }
        content = _content(message) | {"forward_origin": origin}
        return self._send(params, lambda: content, forwarded=True)

    def _copy(self, params: Params, message: Json) -> Json:
        if message.get("has_protected_content"):
            raise bad_request("The message can't be copied")
        content = _content(message)
        if params.text("caption"):
            caption = self._param_caption(params)
            content.pop("caption", None)
            content.pop("caption_entities", None)
            content |= self._text_fields(caption, "caption")
        return {"message_id": self._send(params, lambda: content)["message_id"]}

    def forwardMessage(self, params: Params) -> Json:
        self._writable_chat(params)
        (message,) = self._source_messages(params, "message to forward", many=False)
        return self._forward(params, message)

    def forwardMessages(self, params: Params) -> list[Json]:
        self._writable_chat(params)
        messages = self._source_messages(params, "message to forward", many=True)
        return [
            {"message_id": self._forward(params, message)["message_id"]} for message in messages
        ]

    def copyMessage(self, params: Params) -> Json:
        self._writable_chat(params)
        (message,) = self._source_messages(params, "message to copy", many=False)
        return self._copy(params, message)

    def copyMessages(self, params: Params) -> list[Json]:
        self._writable_chat(params)
        messages = self._source_messages(params, "message to copy", many=True)
        return [self._copy(params, message) for message in messages]

    # --- editing ---

    def _edit(
        self, params: Params, change: Callable[[Json], Json], *, removes: tuple[str, ...] = ()
    ) -> Json:
        if not params.text("chat_id") and not params.number("message_id"):
            if params.text("inline_message_id"):
                raise Unsupported("inline messages")
            raise bad_request("Message identifier is not specified")
        markup = self._param_markup(params)
        person = self._chat(params.text("chat_id"))
        message = self._message(person, params.number("message_id"), "message to edit")
        if message["from"]["id"] != self._state.bot["id"] or message["_locked"]:
            raise bad_request("Message can't be edited")
        edited = {key: value for key, value in message.items() if key not in removes}
        # Without reply_markup an edit removes the inline keyboard.
        edited.pop("reply_markup", None)
        edited |= change(message)
        inline = self._inline_keyboard(markup, editing=True)
        if inline:
            edited["reply_markup"] = inline
        if _same_message(edited, message):
            raise bad_request(
                "message is not modified: specified new message content and reply markup are "
                "exactly the same as a current content and reply markup of the message"
            )
        edited["edit_date"] = int(time.time())
        self._state.messages[person.id, message["message_id"]] = edited
        self._state.record("edit", person.id, edited)
        return _public(edited)

    def editMessageText(self, params: Params) -> Json:
        parsed = self._param_text(params)

        def change(message: Json) -> Json:
            if "text" not in message:
                raise bad_request("There is no text in the message to edit")
            return self._text_fields(parsed)

        return self._edit(params, change, removes=("text", "entities"))

    def editMessageCaption(self, params: Params) -> Json:
        caption = self._param_caption(params)

        def change(message: Json) -> Json:
            kind = _media_kind(message)
            if kind in (None, "sticker", "video_note"):
                raise bad_request("There is no caption in the message to edit")
            return self._text_fields(caption, "caption")

        return self._edit(params, change, removes=("caption", "caption_entities"))

    def editMessageReplyMarkup(self, params: Params) -> Json:
        return self._edit(params, lambda message: {})

    def editMessageMedia(self, params: Params) -> Json:
        if not params.text("media"):
            raise bad_request('Parameter "media" is required')
        item = params.json("media", "Can't parse input media JSON object")
        _, build = self._input_media(params, item)

        def change(message: Json) -> Json:
            if _media_kind(message) in ("sticker", "video_note", "voice"):
                raise bad_request("Message can't be edited")
            return build()

        removes = ("text", "entities", "caption", "caption_entities", *MEDIA_FIELDS)
        return self._edit(params, change, removes=removes)

    def _delete(self, person: Person, message_id: int) -> None:
        message = self._state.messages.pop((person.id, message_id))
        self._state.record("delete", person.id, message)

    def deleteMessage(self, params: Params) -> bool:
        person = self._writable_chat(params)
        self._message(person, params.number("message_id"), "message to delete")
        self._delete(person, params.number("message_id"))
        return True

    def deleteMessages(self, params: Params) -> bool:
        message_ids = _message_ids(params)
        person = self._writable_chat(params)
        for message_id in message_ids:
            if (person.id, message_id) in self._state.messages:
                self._delete(person, message_id)
        return True

    def pinChatMessage(self, params: Params) -> bool:
        person = self._writable_chat(params)
        message = self._message(person, params.number("message_id"), "message to pin")
        self._state.pinned.setdefault(person.id, []).append(message["message_id"])
        return True

    def unpinChatMessage(self, params: Params) -> bool:
        person = self._writable_chat(params)
        pinned = self._state.pinned.get(person.id, [])
        message_id = params.number("message_id")
        if message_id:
            self._message(person, message_id, "message to unpin")
        elif not pinned:
            raise bad_request("Message to unpin not found")
        self._state.pinned[person.id] = [item for item in pinned if item != message_id][
            : None if message_id else -1
        ]
        return True

    def unpinAllChatMessages(self, params: Params) -> bool:
        self._state.pinned.pop(self._writable_chat(params).id, None)
        return True

    def setMessageReaction(self, params: Params) -> bool:
        items = params.json("reaction", "Can't parse reaction types JSON object") or []
        if not params.text("reaction"):
            items = []
        person = self._writable_chat(params)
        message = self._message(person, params.number("message_id"), "message to react")
        emoji = [item.get("emoji") for item in items]
        if any(item not in REACTIONS for item in emoji):
            raise bad_request("REACTION_INVALID")
        if len(emoji) > 1:
            raise bad_request("REACTIONS_TOO_MANY")
        self._state.record(
            "reaction", person.id, {"message_id": message["message_id"], "emoji": emoji}
        )
        return True

    # --- buttons ---

    def answerCallbackQuery(self, params: Params) -> bool:
        query = self._state.callbacks.get(params.text("callback_query_id"))
        if query is None:
            raise bad_request(
                "query is too old and response timeout expired or query ID is invalid"
            )
        text = params.text("text")
        if len(text) > 200:
            raise bad_request("MESSAGE_TOO_LONG")
        answer = {
            "query_id": params.text("callback_query_id"),
            "text": text,
            "show_alert": params.flag("show_alert"),
            "url": params.text("url"),
        }
        query["answered"] = True
        self._state.record("answer", query["chat_id"], answer)
        return True

    # --- files ---

    def getFile(self, params: Params) -> Json:
        if not params.text("file_id"):
            raise bad_request("file_id not specified")
        file = self._state.files.get(params.text("file_id"))
        if file is None:
            raise bad_request("invalid file_id")
        if file.size > media.MAX_DOWNLOAD:
            raise bad_request("file is too big")
        return file.api() | {"file_path": file.path}

    # --- the bot itself ---

    def getMe(self, params: Params) -> Json:
        return self._state.bot | {
            "can_join_groups": True,
            "can_read_all_group_messages": False,
            "supports_inline_queries": False,
            "needs_inline_query_location": False,
            "supports_guest_queries": False,
            "can_connect_to_business": False,
            "has_main_web_app": False,
            "has_topics_enabled": False,
            "has_topic_sidebar": False,
            "allows_users_to_create_topics": False,
            "can_manage_bots": False,
            "supports_join_request_queries": False,
        }

    def getUpdates(self, params: Params) -> list[Json]:
        if params.text("allowed_updates"):
            allowed = _json_or_none(params.text("allowed_updates"))
            if isinstance(allowed, list):
                self._state.allowed_updates = [str(item) for item in allowed]
        limit = min(max(params.number("limit", 100), 1), 100)
        timeout = min(max(params.number("timeout"), 0), 50)
        return self._state.get_updates(params.number("offset"), limit, timeout)

    def setWebhook(self, params: Params) -> bool:
        if params.text("url"):
            raise Unsupported("webhooks, run the bot with long polling")
        return self.deleteWebhook(params)

    def deleteWebhook(self, params: Params) -> bool:
        if params.flag("drop_pending_updates"):
            self._state.updates.clear()
        return True

    def getWebhookInfo(self, params: Params) -> Json:
        return {
            "url": "",
            "has_custom_certificate": False,
            "pending_update_count": len(self._state.updates),
        }

    def _command_key(self, params: Params) -> tuple[str, str, str]:
        scope = _json_or_none(params.text("scope")) or {"type": "default"}
        return "commands", json.dumps(scope, sort_keys=True), params.text("language_code")

    def setMyCommands(self, params: Params) -> bool:
        if not params.text("commands"):
            self._state.settings.pop(self._command_key(params), None)
            return True
        commands = params.json("commands", "Can't parse commands JSON object")
        if not isinstance(commands, list):
            raise bad_request("Expected an Array of BotCommand")
        if len(commands) > 100:
            raise bad_request("BOT_COMMANDS_TOO_MUCH")
        result = []
        for item in commands:
            command = str(item.get("command", "")).removeprefix("/")
            if not re.fullmatch(r"[a-z0-9_]{1,32}", command):
                raise bad_request("BOT_COMMAND_INVALID")
            description = str(item.get("description", "")).strip()
            if not 1 <= len(description) <= 256:
                raise bad_request("BOT_COMMAND_DESCRIPTION_INVALID")
            result.append({"command": command, "description": description})
        self._state.settings[self._command_key(params)] = result
        return True

    def getMyCommands(self, params: Params) -> list[Json]:
        commands: list[Json] = self._state.settings.get(self._command_key(params), [])
        return commands

    def deleteMyCommands(self, params: Params) -> bool:
        self._state.settings.pop(self._command_key(params), None)
        return True

    def _set_text(self, params: Params, field: str, limit: int) -> bool:
        if len(params.text(field)) > limit:
            raise bad_request(f"{field.upper()}_TOO_LONG")
        self._state.settings[field, params.text("language_code")] = params.text(field)
        return True

    def _get_text(self, params: Params, field: str, default: str = "") -> Json:
        return {field: self._state.settings.get((field, params.text("language_code"))) or default}

    def setMyName(self, params: Params) -> bool:
        return self._set_text(params, "name", 64)

    def getMyName(self, params: Params) -> Json:
        return self._get_text(params, "name", self._state.bot["first_name"])

    def setMyDescription(self, params: Params) -> bool:
        return self._set_text(params, "description", 512)

    def getMyDescription(self, params: Params) -> Json:
        return self._get_text(params, "description")

    def setMyShortDescription(self, params: Params) -> bool:
        return self._set_text(params, "short_description", 120)

    def getMyShortDescription(self, params: Params) -> Json:
        return self._get_text(params, "short_description")

    def setChatMenuButton(self, params: Params) -> bool:
        button = _json_or_none(params.text("menu_button")) or {"type": "default"}
        self._state.settings["menu_button", params.text("chat_id")] = button
        return True

    def getChatMenuButton(self, params: Params) -> Json:
        button: Json = self._state.settings.get(
            ("menu_button", params.text("chat_id")), {"type": "default"}
        )
        return button

    def getChat(self, params: Params) -> Json:
        return self._chat(params.text("chat_id")).chat() | {
            "accent_color_id": 0,
            "max_reaction_count": 11,
            "accepted_gift_types": {
                "unlimited_gifts": False,
                "limited_gifts": False,
                "unique_gifts": False,
                "premium_subscription": False,
                "gifts_from_channels": False,
            },
        }

    def getUserProfilePhotos(self, params: Params) -> Json:
        if params.number("user_id") not in self._state.people:
            raise bad_request("user not found")
        return {"total_count": 0, "photos": []}


_HANDLERS: dict[str, Handler] = {
    name.lower(): handler
    for name, handler in vars(Methods).items()
    if callable(handler) and not name.startswith("_")
}


def supported_methods() -> list[str]:
    """Names of the Bot API methods that strictgram implements."""
    return sorted(name for name in vars(Methods) if not name.startswith("_"))


def _json_or_none(text: str) -> Any:
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _message_ids(params: Params) -> list[int]:
    if not params.text("message_ids"):
        raise bad_request("Message identifiers are not specified")
    items = params.json("message_ids", "Can't parse message_ids JSON object")
    if not isinstance(items, list):
        raise bad_request("Expected an Array of message identifiers")
    if len(items) > 100:
        raise bad_request("Too many message identifiers specified")
    try:
        return [int(item) for item in items]
    except (TypeError, ValueError):
        raise bad_request("Can't parse message identifier as a Number") from None


_ACTIONS_BY_VALUE = ("url", "callback_data")
_ACTIONS_BY_PRESENCE = (
    "callback_game",
    "pay",
    "switch_inline_query",
    "switch_inline_query_chosen_chat",
    "switch_inline_query_current_chat",
    "login_url",
    "web_app",
    "copy_text",
    "disabled",
)


def _has_action(button: Json) -> bool:
    return any(button.get(key) for key in _ACTIONS_BY_VALUE) or any(
        button.get(key) is not None for key in _ACTIONS_BY_PRESENCE
    )


def _button_link(what: str, url: str, *, https: bool = False) -> str:
    try:
        link = links.check_link(url)
        if https and not link.startswith("https://"):
            raise links.LinkError("Only HTTPS links are allowed")
    except links.LinkError as error:
        prefix = f"Inline keyboard button {what}"
        raise bad_request(f"{prefix} '{url}' is invalid: {error}") from None
    return link


def _public(message: Json) -> Json:
    return {key: value for key, value in message.items() if not key.startswith("_")}


def _content(message: Json) -> Json:
    fields = ("text", "entities", "caption", "caption_entities", "location", "contact", "dice")
    return copy.deepcopy({key: message[key] for key in (*fields, *MEDIA_FIELDS) if key in message})


def _media_kind(message: Json) -> str | None:
    return next((kind for kind in MEDIA_FIELDS if kind in message), None)


def _same_message(first: Json, second: Json) -> bool:
    def essence(message: Json) -> Json:
        return {key: value for key, value in message.items() if key != "edit_date"}

    return essence(first) == essence(second)
