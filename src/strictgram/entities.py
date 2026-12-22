"""Message formatting, ported from TDLib's MessageEntity.cpp.

The Bot API server parses HTML and Markdown with TDLib, so this module follows the
C++ code closely, including its error messages and byte offsets. It is checked
against TDLib's own test cases, see tests/test_entities.py.

Offsets and lengths of entities are in UTF-16 code units. Offsets in error messages
are in bytes of UTF-8. The parsers therefore work on bytes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from .links import checked_link, link_user_id, tg_params

# TDLib entity name -> (Bot API type, sort priority)
_TYPES: dict[str, tuple[str, int]] = {
    "Mention": ("mention", 50),
    "Hashtag": ("hashtag", 50),
    "Cashtag": ("cashtag", 50),
    "BotCommand": ("bot_command", 50),
    "Url": ("url", 50),
    "EmailAddress": ("email", 50),
    "Bold": ("bold", 90),
    "Italic": ("italic", 91),
    "Underline": ("underline", 92),
    "Strikethrough": ("strikethrough", 93),
    "Spoiler": ("spoiler", 94),
    "BlockQuote": ("blockquote", 0),
    "ExpandableBlockQuote": ("expandable_blockquote", 0),
    "Code": ("code", 20),
    "Pre": ("pre", 11),
    "PreCode": ("pre", 10),
    "TextUrl": ("text_link", 49),
    "MentionName": ("text_mention", 49),
    "CustomEmoji": ("custom_emoji", 99),
    "FormattedDate": ("date_time", 30),
}
_BY_API_TYPE = {api: name for name, (api, _) in _TYPES.items() if name != "PreCode"}

_SPLITTABLE = ("Bold", "Italic", "Underline", "Strikethrough", "Spoiler")
_BLOCKQUOTE = ("BlockQuote", "ExpandableBlockQuote")
_PRE = ("Pre", "Code", "PreCode", "FormattedDate")
_CONTINUOUS = (
    *("Mention", "Hashtag", "BotCommand", "Url", "EmailAddress", "TextUrl", "MentionName"),
    *("Cashtag", "CustomEmoji"),
)
_NEEDS_ARGUMENT = ("TextUrl", "MentionName", "CustomEmoji", "FormattedDate")

_SPACE = b" \t\r\n\0\v"
_ALNUM = b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_DATE_FLAGS = {"t": 2, "T": 4, "d": 8, "D": 16, "w": 32, "W": 32}


class ParseError(ValueError):
    """The text can't be parsed; the message is the one TDLib gives."""


@dataclass
class Entity:
    """A formatted range. ``arg`` depends on the type: a URL, a language, an id."""

    type: str
    offset: int
    length: int
    arg: Any = ""

    @property
    def end(self) -> int:
        return self.offset + self.length

    @property
    def order(self) -> tuple[int, int, int]:
        return (self.offset, -self.length, _TYPES[self.type][1])


def utf16_len(text: str) -> int:
    """Length of the text in UTF-16 code units, the unit of entity offsets."""
    return len(text) + sum(char > "\uffff" for char in text)


def utf16_slice(text: str, offset: int, length: int) -> str:
    """The part of the text that an entity covers."""
    data = text.encode("utf-16-le", "surrogatepass")
    return data[offset * 2 : (offset + length) * 2].decode("utf-16-le", "replace")


def _width(byte: int) -> int:
    """UTF-16 units contributed by a UTF-8 byte: continuation bytes add nothing."""
    if byte & 0xC0 == 0x80:
        return 0
    return 2 if byte >= 0xF0 else 1


def _sorted(entities: Iterable[Entity]) -> list[Entity]:
    return sorted(entities, key=lambda entity: entity.order)


# --- HTML -------------------------------------------------------------------------

_HTML_ENTITIES = {b"lt": "<", b"gt": ">", b"amp": "&", b"quot": '"'}
_HTML_TAGS = {
    "i": "Italic",
    "em": "Italic",
    "b": "Bold",
    "strong": "Bold",
    "s": "Strikethrough",
    "strike": "Strikethrough",
    "del": "Strikethrough",
    "u": "Underline",
    "ins": "Underline",
    "tg-spoiler": "Spoiler",
    "span": "Spoiler",
    "tg-emoji": "CustomEmoji",
    "tg-time": "FormattedDate",
    "a": "TextUrl",
    "pre": "Pre",
    "code": "Code",
    "blockquote": "BlockQuote",
}
_CHAR_REF = re.compile(rb"&(?:#[xX]([0-9a-fA-F]*)|#([0-9]*)|([a-zA-Z]*))")


@dataclass
class _Tag:
    name: str
    arg: str
    date: int
    offset: int
    begin: int


def _decode_char_ref(text: bytes, pos: int) -> tuple[str, int]:
    """Decode "&...;" at pos. Return the character ("" if unsupported) and its end."""
    match = _CHAR_REF.match(text, pos)
    assert match is not None
    end = match.end()
    if match.group(3) is not None:
        char = _HTML_ENTITIES.get(match.group(3), "")
    else:
        hexadecimal, decimal = match.group(1), match.group(2)
        code = int(hexadecimal or b"0", 16) if hexadecimal is not None else int(decimal or b"0")
        char = "" if code == 0 or code >= 0x10FFFF or end - pos >= 10 else chr(code)
    if not char:
        return "", pos
    return char, end + 1 if text[end] == ord(";") else end


def _lower(data: bytes) -> str:
    return data.lower().decode("utf-8", "replace")


def _parse_date(unix: int, date_format: str) -> tuple[int, int]:
    if date_format in ("r", "R"):
        return unix, 1
    flags = 0
    for char in date_format:
        if char not in _DATE_FLAGS:
            raise ParseError("Invalid date format used")
        flags |= _DATE_FLAGS[char]
    return unix, flags


def _parse_start_tag(text: bytes, begin: int, i: int) -> tuple[_Tag, int]:
    """Parse the tag whose '<' is at begin; i is the next position."""
    while text[i] not in _SPACE and text[i] != ord(">"):
        i += 1
    if text[i] == 0:
        raise ParseError(f"Unclosed start tag at byte offset {begin}")
    tag = _Tag(_lower(text[begin + 1 : i]), "", 0, 0, 0)
    if tag.name not in _HTML_TAGS:
        raise ParseError(f'Unsupported start tag "{tag.name}" at byte offset {begin}')

    def skip_space(i: int) -> int:
        while text[i] != 0 and text[i] in _SPACE:
            i += 1
        return i

    unclosed = ParseError(f'Unclosed start tag "{tag.name}" at byte offset {begin}')
    while text[i] != ord(">"):
        i = skip_space(i)
        if text[i] == ord(">"):
            break
        name_begin = i
        while text[i] not in _SPACE and text[i] not in b"=>/\"'":
            i += 1
        name = text[name_begin:i]
        if not name:
            raise ParseError(f'Empty attribute name in the tag "{tag.name}" at byte offset {begin}')
        i = skip_space(i)
        if text[i] != ord("="):
            if text[i] == 0:
                raise unclosed
            if tag.name == "blockquote" and name == b"expandable":
                tag.arg = "1"
            continue
        i = skip_space(i + 1)
        if text[i] == 0:
            raise unclosed

        if text[i] in b"\"'":
            quote = text[i]
            i += 1
            raw = bytearray()
            while text[i] != quote and text[i] != 0:
                if text[i] == ord("&"):
                    char, end = _decode_char_ref(text, i)
                    if char:
                        raw += char.encode("utf-8", "surrogatepass")
                        i = end
                        continue
                raw.append(text[i])
                i += 1
            if text[i] == quote:
                i += 1
            value = raw.decode("utf-8", "replace")
        else:
            token_begin = i
            while text[i] in _ALNUM or text[i] in b".-":
                i += 1
            value = _lower(text[token_begin:i])
            if text[i] not in _SPACE and text[i] != ord(">"):
                raise ParseError(f"Unexpected end of name token at byte offset {token_begin}")
        if text[i] == 0:
            raise ParseError(f"Unclosed start tag at byte offset {begin}")

        match (tag.name, name):
            case ("a", b"href") | ("tg-emoji", b"emoji-id") | ("tg-time", b"format"):
                tag.arg = value
            case ("code", b"class") if value.startswith("language-"):
                tag.arg = value[9:]
            case ("span", b"class") if value.startswith("tg-"):
                tag.arg = value[3:]
            case ("blockquote", b"expandable"):
                tag.arg = "1"
            case ("tg-time", b"unix"):
                digits = re.match(r"-?[0-9]*", value)
                tag.date = int(digits.group()) if digits and digits.group().strip("-") else 0
    if tag.name == "span" and tag.arg != "spoiler":
        raise ParseError(f'Tag "span" must have class "tg-spoiler" at byte offset {begin}')
    return tag, i


def _close_tag(tag: _Tag, content: bytes, end_offset: int, entities: list[Entity]) -> None:
    """Add the entity of a closed, non-empty tag."""
    entity = Entity(_HTML_TAGS[tag.name], tag.offset, end_offset - tag.offset)
    previous = entities[-1] if entities else None
    same_range = previous is not None and (previous.offset, previous.length) == (
        entity.offset,
        entity.length,
    )
    match tag.name:
        case "tg-emoji":
            if not re.fullmatch(r"-?[1-9][0-9]*", tag.arg):
                raise ParseError("Invalid custom emoji identifier specified")
            entity.arg = int(tag.arg)
        case "tg-time":
            entity.arg = _parse_date(tag.date, tag.arg)
            if tag.date <= 0:
                return
        case "a":
            _set_link(entity, tag.arg or content.decode("utf-8", "replace"))
            if not entity.arg:
                return
        case "pre" if same_range and previous and previous.type == "Code" and previous.arg:
            previous.type = "PreCode"
            return
        case "code" if same_range and previous and previous.type == "Pre" and tag.arg:
            previous.type, previous.arg = "PreCode", tag.arg
            return
        case "code":
            entity.arg = tag.arg
        case "blockquote" if tag.arg:
            entity.type = "ExpandableBlockQuote"
    entities.append(entity)


def _set_link(entity: Entity, url: str) -> None:
    user_id = link_user_id(url)
    if user_id:
        entity.type, entity.arg = "MentionName", user_id
    else:
        entity.arg = checked_link(url)


def parse_html(source: str) -> tuple[str, list[Entity]]:
    """Parse text sent with parse_mode=HTML."""
    size = len(source.encode("utf-8"))
    text = source.encode("utf-8") + bytes(4)  # reading past the end gives zeros, as in C++
    result = bytearray()
    entities: list[Entity] = []
    nested: list[_Tag] = []
    offset = 0
    i = 0
    while i < size:
        byte = text[i]
        if byte == ord("&"):
            char, end = _decode_char_ref(text, i)
            if char:
                offset += 1 + (char > "\uffff")
                result += char.encode("utf-8", "surrogatepass")
                i = end
                continue
        if byte != ord("<"):
            offset += _width(byte)
            result.append(byte)
            i += 1
            continue

        begin = i
        i += 1
        if text[i] != ord("/"):
            tag, i = _parse_start_tag(text, begin, i)
            tag.offset, tag.begin = offset, len(result)
            nested.append(tag)
        else:
            if not nested:
                raise ParseError(f"Unexpected end tag at byte offset {begin}")
            while text[i] not in _SPACE and text[i] != ord(">"):
                i += 1
            end_name = _lower(text[begin + 2 : i])
            while text[i] != 0 and text[i] in _SPACE:
                i += 1
            if text[i] != ord(">"):
                raise ParseError(f"Unclosed end tag at byte offset {begin}")
            tag = nested.pop()
            if end_name and end_name != tag.name:
                raise ParseError(
                    f"Unmatched end tag at byte offset {begin}, "
                    f'expected "</{tag.name}>", found "</{end_name}>"'
                )
            if offset > tag.offset:
                _close_tag(tag, bytes(result[tag.begin :]), offset, entities)
        i += 1
    if nested:
        raise ParseError(f'Can\'t find end tag corresponding to start tag "{nested[-1].name}"')
    for entity in entities:
        if entity.type == "Code":
            entity.arg = ""
    try:
        return result.decode("utf-8"), _sorted(entities)
    except UnicodeDecodeError:
        raise ParseError(
            "Text contains invalid Unicode characters after decoding HTML entities, "
            "check for unmatched surrogate code units"
        ) from None


# --- Markdown ---------------------------------------------------------------------


def _parse_language(text: bytes, i: int, size: int) -> tuple[str, int]:
    """Parse what follows an opening ```: a language and one line break."""
    language = ""
    end = i
    while text[end] not in _SPACE and text[end] != ord("`"):
        end += 1
    if i != end and end < size and text[end] != ord("`"):
        language = text[i:end].decode("utf-8", "replace")
        i = end
    if text[i] in b"\r\n":
        i += 2 if text[i + 1] in b"\r\n" and text[i] != text[i + 1] else 1
    return language, i


def parse_markdown(source: str) -> tuple[str, list[Entity]]:
    """Parse text sent with the legacy parse_mode=Markdown."""
    size = len(source.encode("utf-8"))
    text = source.encode("utf-8") + bytes(4)
    result = bytearray()
    entities: list[Entity] = []
    offset = 0
    i = 0
    while i < size:
        byte = text[i]
        if byte == ord("\\") and text[i + 1] in b"_*`[":
            result.append(text[i + 1])
            offset += 1
            i += 2
            continue
        if byte not in b"_*`[":
            offset += _width(byte)
            result.append(byte)
            i += 1
            continue

        begin = i
        end_char = ord("]") if byte == ord("[") else byte
        is_pre = text.startswith(b"```", i)
        language = ""
        i += 1
        if is_pre:
            language, i = _parse_language(text, i + 2, size)
        entity = Entity("", offset, 0)
        content_begin = len(result)
        while i < size and (text[i] != end_char or (is_pre and text[i : i + 3] != b"```")):
            offset += _width(text[i])
            result.append(text[i])
            i += 1
        if i == size:
            raise ParseError(f"Can't find end of the entity starting at byte offset {begin}")
        entity.length = offset - entity.offset
        if entity.length:
            match chr(byte):
                case "_":
                    entity.type = "Italic"
                case "*":
                    entity.type = "Bold"
                case "`" if is_pre:
                    entity.type, entity.arg = "PreCode" if language else "Pre", language
                case "`":
                    entity.type = "Code"
                case _:
                    entity.type = "TextUrl"
                    url = bytes(result[content_begin:])
                    if text[i + 1] == ord("("):
                        i += 2
                        url_begin = i
                        while i < size and text[i] != ord(")"):
                            i += 1
                        url = text[url_begin:i]
                    _set_link(entity, url.decode("utf-8", "replace"))
            if entity.arg or entity.type != "TextUrl":
                entities.append(entity)
        i += 3 if is_pre else 1
    return result.decode("utf-8"), entities


@dataclass
class _Open:
    type: str
    arg: str
    offset: int
    byte_offset: int
    begin: int

    def missing_end(self) -> ParseError:
        return ParseError(f"Can't find end of {self.type} entity at byte offset {self.byte_offset}")


def _closes(kind: str, text: bytes, i: int) -> bool:
    match kind:
        case "Bold":
            return text[i] == ord("*")
        case "Italic":
            return text[i] == ord("_") and text[i + 1] != ord("_")
        case "Underline":
            return text.startswith(b"__", i)
        case "Strikethrough":
            return text[i] == ord("~")
        case "Spoiler":
            return text.startswith(b"||", i)
        case "Code":
            return text[i] == ord("`")
        case "Pre" | "PreCode":
            return text.startswith(b"```", i)
        case "TextUrl" | "CustomEmoji":
            return text[i] == ord("]")
    return False


def _is_escape(text: bytes, i: int) -> bool:
    return text[i] == ord("\\") and 0 < text[i + 1] <= 126


def _parse_url_part(text: bytes, i: int, size: int) -> tuple[str, int]:
    """Parse the URL after "(", return it with the position of ")"."""
    begin = i
    url = bytearray()
    while i < size and text[i] != ord(")"):
        if _is_escape(text, i):
            i += 1
        url.append(text[i])
        i += 1
    if text[i] != ord(")"):
        raise ParseError(f"Can't find end of a URL at byte offset {begin}")
    return url.decode("utf-8", "replace"), i


def _set_tg_link(entity: Entity, url: str) -> None:
    """Resolve ![x](tg://emoji?id=...) and ![x](tg://time?unix=...)."""
    emoji_id = (tg_params(url, "emoji") or {}).get("id", "")
    if re.fullmatch(r"-?[1-9][0-9]{0,18}", emoji_id):
        entity.arg = int(emoji_id)
        return
    date = tg_params(url, "time") or {}
    if re.fullmatch(r"[1-9][0-9]{0,9}", date.get("unix", "")):
        try:
            entity.arg = _parse_date(int(date["unix"]), date.get("format", ""))
        except ParseError:
            pass
        else:
            entity.type = "FormattedDate"
            return
    raise ParseError("Invalid tg://emoji or tg://time URL specified")


def parse_markdown_v2(source: str) -> tuple[str, list[Entity]]:
    """Parse text sent with parse_mode=MarkdownV2."""
    size = len(source.encode("utf-8"))
    text = source.encode("utf-8") + bytes(4)
    result = bytearray()
    entities: list[Entity] = []
    nested: list[_Open] = []
    offset = 0
    have_quote = False
    can_start_quote = True
    i = 0
    while i < size:
        byte = text[i]
        if _is_escape(text, i):
            i += 1
            offset += 1
            result.append(text[i])
            if text[i] != ord("\r"):
                can_start_quote = text[i] == ord("\n")
            i += 1
            continue
        in_code = bool(nested) and nested[-1].type in ("Code", "Pre", "PreCode")
        if byte not in (b"`" if in_code else b"_*[]()~`>#+-=|{}.!\n"):
            offset += _width(byte)
            if _width(byte) and byte != ord("\r"):
                can_start_quote = False
            result.append(byte)
            i += 1
            continue

        ends_quote = have_quote and byte == ord("\n") and text[i + 1] != ord(">")
        if not nested or not (ends_quote or _closes(nested[-1].type, text, i)):
            # The beginning of an entity, a line break or a mistake.
            begin = i
            arg = ""
            match chr(byte):
                case "_" if text[i + 1] == ord("_"):
                    kind = "Underline"
                    i += 1
                case "_":
                    kind = "Italic"
                case "*":
                    kind = "Bold"
                case "~":
                    kind = "Strikethrough"
                case "|" if text[i + 1] == ord("|"):
                    kind = "Spoiler"
                    i += 1
                case "[":
                    kind = "TextUrl"
                case "`" if text.startswith(b"```", i):
                    arg, i = _parse_language(text, i + 3, size)
                    kind = "PreCode" if arg else "Pre"
                    i -= 1
                case "`":
                    kind = "Code"
                case "!" if text[i + 1] == ord("["):
                    kind = "CustomEmoji"
                    i += 1
                case "\n":
                    kind = ""
                    offset += 1
                    result.append(byte)
                    can_start_quote = True
                case ">" if can_start_quote:
                    kind = "" if have_quote else "BlockQuote"
                    have_quote = True
                case char:
                    raise ParseError(
                        f"Character '{char}' is reserved and must be escaped "
                        "with the preceding '\\'"
                    )
            if kind:
                nested.append(_Open(kind, arg, offset, begin, len(result)))
            i += 1
            continue

        # The end of an entity.
        opened = nested.pop()
        kind = opened.type
        if byte == ord("\n") and kind != "BlockQuote":
            # "||" right before the end of a quote makes the quote expandable.
            just_opened = opened.byte_offset == i - 2 or (
                opened.byte_offset == i - 3 and result[-1:] == b"\r"
            )
            if kind != "Spoiler" or not just_opened:
                raise opened.missing_end()
            opened = nested.pop()
            if opened.type != "BlockQuote":
                raise opened.missing_end()
            kind = "ExpandableBlockQuote"
        entity = Entity(kind, opened.offset, offset - opened.offset, opened.arg)
        keep = entity.length > 0
        match kind:
            case "Underline" | "Spoiler":
                i += 1
            case "Pre" | "PreCode":
                i += 2
            case "TextUrl":
                url = result[opened.begin :].decode("utf-8", "replace")
                if text[i + 1] == ord("("):
                    url, i = _parse_url_part(text, i + 2, size)
                _set_link(entity, url)
                keep = keep and bool(entity.arg)
            case "CustomEmoji":
                if text[i + 1] != ord("("):
                    raise ParseError("The entity must contain a tg://emoji or tg://time URL")
                url, i = _parse_url_part(text, i + 2, size)
                _set_tg_link(entity, url)
            case "BlockQuote" | "ExpandableBlockQuote":
                have_quote = False
                can_start_quote = True
                result.append(byte)
                offset += 1
                entity.length += 1
                keep = True
        if keep:
            entities.append(entity)
        i += 1

    if have_quote:
        kind = "BlockQuote"
        if nested[-1].type == "Spoiler" and nested[-1].byte_offset == size - 2:
            nested.pop()
            kind = "ExpandableBlockQuote"
        if nested[-1].type == "BlockQuote":
            opened = nested.pop()
            if offset != opened.offset:
                entities.append(Entity(kind, opened.offset, offset - opened.offset))
    if nested:
        raise nested[-1].missing_end()
    return result.decode("utf-8"), _sorted(entities)


# --- Normalization ----------------------------------------------------------------


def _are_valid(entities: list[Entity]) -> bool:
    ends = dict.fromkeys(_SPLITTABLE, -1)
    stack: list[Entity] = []
    for entity in entities:
        while stack and entity.offset >= stack[-1].end:
            stack.pop()
        if stack:
            open_types = {parent.type for parent in stack}
            if entity.end > stack[-1].end or entity.type in open_types:
                return False
            if stack[-1].type in _PRE or not open_types.isdisjoint(_SPLITTABLE):
                return False
            if entity.type in _PRE and not open_types.issubset(_BLOCKQUOTE):
                return False
            if entity.type in _CONTINUOUS + _BLOCKQUOTE and not open_types.isdisjoint(_CONTINUOUS):
                return False
            if entity.type in _BLOCKQUOTE and not open_types.isdisjoint(_BLOCKQUOTE):
                return False
        if entity.type in _SPLITTABLE:
            if ends[entity.type] >= entity.offset:
                return False
            ends[entity.type] = entity.end
        stack.append(entity)
    return True


def _drop_intersecting(entities: list[Entity]) -> list[Entity]:
    kept: list[Entity] = []
    for entity in entities:
        if not kept or entity.offset >= kept[-1].end:
            kept.append(entity)
    return kept


def _drop_crossing(entities: list[Entity], quotes: list[Entity]) -> list[Entity]:
    """Drop entities that cross the border of a quote; those inside it can stay."""

    def crosses(entity: Entity) -> bool:
        quote = next((quote for quote in quotes if quote.end > entity.offset), None)
        if quote is None:
            return False
        return quote.end < entity.end or entity.offset < quote.offset < entity.end

    return [entity for entity in entities if not crosses(entity)]


def _split(entities: list[Entity], others: list[Entity]) -> list[Entity]:
    """Cut bold, italic and so on at the borders of other entities."""
    begin = dict.fromkeys(_SPLITTABLE, 0)
    end = dict.fromkeys(_SPLITTABLE, 0)
    result: list[Entity] = []
    index = 0

    def flush(offset: int) -> None:
        for kind in _SPLITTABLE:
            if end[kind] != 0 and begin[kind] < offset:
                stop = min(end[kind], offset)
                result.append(Entity(kind, begin[kind], stop - begin[kind]))
                if end[kind] <= offset:
                    begin[kind] = end[kind] = 0
                else:
                    begin[kind] = offset

    def add_until(offset: int) -> None:
        nonlocal index
        while index < len(entities) and entities[index].offset < offset:
            entity = entities[index]
            if end[entity.type] != 0 and entity.offset <= end[entity.type]:
                end[entity.type] = max(end[entity.type], entity.end)
            else:
                flush(entity.offset)
                begin[entity.type], end[entity.type] = entity.offset, entity.end
            index += 1
        flush(offset)

    stack: list[Entity] = []

    def move_to(offset: int) -> None:
        while stack and offset >= stack[-1].end:
            size = len(result)
            add_until(stack[-1].end)
            if stack[-1].type in _PRE:
                del result[size:]  # code can't be bold
            stack.pop()
        add_until(offset)

    for other in others:
        move_to(other.offset)
        stack.append(other)
    move_to(1 << 31)
    return _sorted(result)


def _merge(
    entities: list[Entity], transform: Callable[[list[Entity], list[Entity]], list[Entity]]
) -> list[Entity]:
    quotes = [entity for entity in entities if entity.type in _BLOCKQUOTE]
    splittable = [entity for entity in entities if entity.type in _SPLITTABLE]
    rest = [entity for entity in entities if entity.type not in _BLOCKQUOTE + _SPLITTABLE]
    rest = _sorted(transform(rest, quotes))
    return _sorted(rest + _split(splittable, rest)) if splittable else rest


def fix_entities(entities: list[Entity]) -> list[Entity]:
    """Bring entities to the only form the Telegram server stores."""
    entities = _sorted(entities)
    if _are_valid(entities):
        return entities

    def transform(rest: list[Entity], quotes: list[Entity]) -> list[Entity]:
        quotes = _drop_intersecting(quotes)
        return _drop_crossing(_drop_intersecting(rest), quotes) + quotes

    return _merge(entities, transform)


def _add_found(entities: list[Entity], found: list[Entity]) -> list[Entity]:
    """Add automatically found entities where they don't cross explicit ones."""
    if not found:
        return entities

    def transform(rest: list[Entity], quotes: list[Entity]) -> list[Entity]:
        allowed = [
            entity
            for entity in _drop_crossing(found, quotes)
            if all(entity.end <= old.offset or old.end <= entity.offset for old in rest)
        ]
        return rest + allowed + quotes

    return _merge(entities, transform)


_HASHTAG_CHAR = r"\w\u200c\u00b7\u0d80-\u0dff"
_USERNAME = r"[A-Za-z0-9_]{3,32}"
_MENTION = re.compile(r"(?<!\w)@([A-Za-z0-9_]{2,32})(?!\w)")
_COMMAND = re.compile(rf"(?<![\w/<>])/[A-Za-z0-9_]{{1,64}}(?:@{_USERNAME}|(?!@))(?![\w/<>])")
_HASHTAG = re.compile(rf"(?<![{_HASHTAG_CHAR}])#([{_HASHTAG_CHAR}]+)(@{_USERNAME})?")
_CASHTAG = re.compile(
    rf"(?<![${_HASHTAG_CHAR}])\$(?:1INCH|[A-Z]{{1,8}})(?:@{_USERNAME})?(?![${_HASHTAG_CHAR}])"
)
_EMAIL = re.compile(r"(?<![\w.+:/@-])[\w.+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?![\w@-])")
_URL = re.compile(
    r"(?<![\w@/.#-])(?:(?:https?|tg|ton)://[^\s<>\"«»]+"
    r"|(?:[A-Za-z0-9-]+\.)+(?:com|org|net|ru|kz|me|io|dev|app|info|ai|uk|de|eu)"
    r"(?![\w.@-])(?::\d+)?(?:[/?#][^\s<>\"«»]*)?)"
)


def find_spans(text: str) -> list[Entity]:
    """Find mentions, commands, hashtags, cashtags, URLs and e-mails in plain text.

    Mentions, commands, hashtags and cashtags follow TDLib. URL detection is simpler:
    a link needs a scheme or one of the common top-level domains.
    """
    spans: list[tuple[str, int, int]] = []
    for match in _MENTION.finditer(text):
        name = match.group(1)
        if len(name) >= 4 or name.lower() in ("ads", "gif", "nft", "pic", "ufc", "vid"):
            spans.append(("Mention", match.start(), match.end()))
    spans += [("BotCommand", *match.span()) for match in _COMMAND.finditer(text)]
    for match in _HASHTAG.finditer(text):
        tag = match.group(1)[:256]
        end = match.end() if len(match.group(1)) <= 256 else match.start() + 257
        if text[match.end() : match.end() + 1] != "#" and any(char.isalpha() for char in tag):
            spans.append(("Hashtag", match.start(), end))
    spans += [("Cashtag", *match.span()) for match in _CASHTAG.finditer(text)]
    spans += [("EmailAddress", *match.span()) for match in _EMAIL.finditer(text)]
    for match in _URL.finditer(text):
        url = match.group().rstrip(".:;,('?!`…")
        if checked_link(url):
            spans.append(("Url", match.start(), match.start() + len(url)))
    return [
        Entity(kind, utf16_len(text[:begin]), utf16_len(text[begin:end]))
        for kind, begin, end in spans
    ]


def find_entities(text: str) -> list[Entity]:
    """Find automatic entities, keeping the first one where they overlap."""
    return _drop_intersecting(_sorted(find_spans(text)))


_BLANK = re.compile(
    "[ \n\u00a0\u1680\u180e\u2000-\u200f\u202e\u202f\u205f\u2800\u3000\ufeff\ufffc"
    "\U000e0000-\U000e007f]*"
)
_SKIPPED = set("\r\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u0333\u033f\u030a")
_DIRECTION_MARKS = re.compile("[\u200e\u200f]+(?=[\u200e\u200f])")


def _clean(text: str, entities: list[Entity]) -> str:
    """Replace control characters, drop invisible ones and shift the entities."""
    result: list[str] = []
    new_offset = [0]  # UTF-16 offset in the source -> offset in the result
    boundary = [True]
    byte_offset = [0]
    for char in text:
        size = 1 + (char > "\uffff")
        keep = char not in _SKIPPED
        if keep:
            result.append(" " if char < " " and char != "\n" else char)
        if size == 2:
            new_offset.append(new_offset[-1] + 1)
            boundary.append(False)
            byte_offset.append(byte_offset[-1] + 4)
        new_offset.append(new_offset[-1] + (1 if keep else 0))
        boundary.append(True)
        byte_offset.append(byte_offset[-1] + (0 if size == 2 else len(char.encode())))
    last = len(new_offset) - 1
    for entity in entities:
        if entity.offset > last:
            raise ParseError(
                f"Entity begins after the end of the text at UTF-16 offset {entity.offset}"
            )
        if not boundary[entity.offset]:
            raise ParseError(
                "Entity begins in a middle of a UTF-16 symbol at byte offset "
                f"{byte_offset[entity.offset]}"
            )
        if entity.end > last:
            raise ParseError(
                f"Entity beginning at UTF-16 offset {entity.offset} ends after the end "
                f"of the text at UTF-16 offset {entity.end}"
            )
        if not boundary[entity.end]:
            raise ParseError(
                f"Entity beginning at UTF-16 offset {entity.offset} ends in a middle of "
                f"a UTF-16 symbol at byte offset {byte_offset[entity.end]}"
            )
    for entity in entities:
        begin, end = new_offset[entity.offset], new_offset[entity.end]
        entity.offset, entity.length = begin, end - begin
    return _DIRECTION_MARKS.sub(lambda match: "\u200c" * len(match.group()), "".join(result))


def _drop_empty(entities: list[Entity]) -> list[Entity]:
    return [
        entity
        for entity in entities
        if entity.length > 0 and (entity.arg or entity.type not in _NEEDS_ARGUMENT)
    ]


def fix_formatted_text(
    text: str,
    entities: list[Entity],
    *,
    allow_empty: bool = False,
    detect: bool = True,
    trim: bool = True,
) -> tuple[str, list[Entity]]:
    """Clean and trim the text the way Telegram does before it stores a message."""
    for entity in entities:
        if not 0 <= entity.offset <= 1_000_000:
            raise ParseError(f"Receive an entity with incorrect offset {entity.offset}")
        if not 0 <= entity.length <= 1_000_000:
            raise ParseError(f"Receive an entity with incorrect length {entity.length}")
    entities = fix_entities(_drop_empty([replace(entity) for entity in entities]))
    text = _clean(text, entities)
    if not text.strip(" \n"):
        if allow_empty:
            return "", []
        raise ParseError("Text must be non-empty")
    entities = fix_entities(_drop_empty(entities))

    if trim:
        text = text.rstrip(" \n")
        size = utf16_len(text)
        entities = [entity for entity in entities if entity.offset < size]
        for entity in entities:
            entity.length = min(entity.length, size - entity.offset)
        entities = _sorted(entities)
        # Leading spaces go too, but only up to the first entity.
        limit = entities[0].offset if entities else size
        leading = 0
        while leading < limit and text[leading] in " \n":
            leading += 1
        text = text[leading:]
        for entity in entities:
            entity.offset -= leading

    if _BLANK.fullmatch(text):
        if not allow_empty:
            raise ParseError("Text must be non-empty")
        return "", []
    if detect:
        entities = _add_found(entities, find_entities(text))
    return text, entities


# --- Bot API JSON -----------------------------------------------------------------


def to_api(entities: list[Entity], user: Callable[[int], dict[str, Any] | None]) -> list[Any]:
    """Serialize entities as MessageEntity objects."""
    result = []
    for entity in entities:
        item: dict[str, Any] = {
            "type": _TYPES[entity.type][0],
            "offset": entity.offset,
            "length": entity.length,
        }
        match entity.type:
            case "PreCode":
                item["language"] = entity.arg
            case "TextUrl":
                item["url"] = entity.arg
            case "CustomEmoji":
                item["custom_emoji_id"] = str(entity.arg)
            case "FormattedDate":
                item["unix_time"] = entity.arg[0]
            case "MentionName":
                mentioned = user(entity.arg)
                if mentioned is None:
                    continue  # Telegram drops mentions of users the bot has never met
                item["user"] = mentioned
        result.append(item)
    return result


def from_api(items: Any) -> list[Entity]:
    """Parse MessageEntity objects sent by a bot. Automatic types are ignored."""
    entities = []
    for item in items:
        kind = _BY_API_TYPE.get(item.get("type", ""))
        if kind is None or "offset" not in item or "length" not in item:
            raise ParseError("Can't parse MessageEntity: Unsupported type specified")
        if kind in ("Mention", "Hashtag", "Cashtag", "BotCommand", "Url", "EmailAddress"):
            continue
        entity = Entity(kind, int(item["offset"]), int(item["length"]))
        match kind:
            case "Pre" if item.get("language"):
                entity.type, entity.arg = "PreCode", item["language"]
            case "TextUrl":
                _set_link(entity, item.get("url", ""))
            case "MentionName":
                entity.arg = int(item.get("user", {}).get("id", 0))
            case "CustomEmoji":
                entity.arg = int(item.get("custom_emoji_id", 0))
            case "FormattedDate":
                entity.arg = (int(item.get("unix_time", 0)), 0)
        entities.append(entity)
    return entities
