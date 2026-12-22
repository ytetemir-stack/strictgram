"""Extract test cases from TDLib's test/message_entities.cpp into JSON.

    python tools/extract_td_tests.py path/to/td tests/data/td_message_entities.json

Only calls whose arguments are all literals are taken; calls that use variables or
loops are skipped and counted.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

FUNCTIONS = {
    "check_parse_html": "html",
    "check_parse_markdown": "markdown_v2",
    "check_parse_markdown_v1": "markdown",
    "check_fix_formatted_text": "fix",
    "check_mention": "mention",
    "check_bot_command": "bot_command",
    "check_hashtag": "hashtag",
    "check_cashtag": "cashtag",
}
TOKEN = re.compile(
    r"""\s+|//[^\n]*|(?:u8)?(?P<string>"(?:[^"\\]|\\.)*")|(?P<number>-?\d+)"""
    r"""|(?P<name>[A-Za-z_][\w:<>]*)|(?P<punct>[(){},+.\[\]*/-])""",
    re.DOTALL,
)


class Skip(Exception):
    """The call uses something other than literals."""


def tokenize(source: str, pos: int) -> list[tuple[str, str]]:
    """Return tokens from the opening parenthesis at pos to its closing pair."""
    tokens: list[tuple[str, str]] = []
    depth = 0
    while True:
        match = TOKEN.match(source, pos)
        if match is None:
            raise Skip
        pos = match.end()
        if match.lastgroup is None:
            continue
        value = match.group(match.lastgroup)
        tokens.append((match.lastgroup, value))
        if match.lastgroup == "punct":
            depth += (value in "({") - (value in ")}")
            if depth == 0:
                return tokens


def literal(token: str) -> str:
    text: str = ast.literal_eval(token)
    # "\xe2\x80\x8f" in C++ is three bytes of UTF-8, not three characters.
    return text.encode("latin-1").decode() if "\\x" in token and text.isascii() is False else text


class Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens = tokens
        self.pos = 0

    def next(self) -> tuple[str, str]:
        self.pos += 1
        return self.tokens[self.pos - 1]

    def items(self, close: str) -> list[object]:
        result: list[object] = []
        while self.tokens[self.pos] != ("punct", close):
            result.append(self.value())
            if self.tokens[self.pos] == ("punct", ","):
                self.pos += 1
        self.pos += 1
        return result

    def value(self) -> object:
        kind, value = self.next()
        if kind == "string":
            text = literal(value)
            while self.tokens[self.pos][0] == "string":
                text += literal(self.next()[1])
            return text
        if kind == "number":
            return int(value)
        if value == "{":
            return self.items("}")
        if value in ("true", "false"):
            return value == "true"
        if value.startswith("td::MessageEntity::Type::"):
            return value.rpartition("::")[2]
        if value in ("td::CustomEmojiId", "td::UserId", "static_cast<td::int64>"):
            assert self.next() == ("punct", "(")
            (inner,) = self.items(")")
            return inner
        if value == "td::FormattedDate":
            assert self.next() == ("punct", "{")
            return self.items("}")
        raise Skip


def main() -> None:
    td, output = Path(sys.argv[1]), Path(sys.argv[2])
    source = (td / "test/message_entities.cpp").read_text(encoding="utf-8")
    commit = subprocess.check_output(["git", "-C", str(td), "rev-parse", "HEAD"], text=True)
    cases: dict[str, list[object]] = {name: [] for name in FUNCTIONS.values()}
    skipped = 0
    for match in re.finditer(r"^ +(check_\w+)(?=\()", source, re.MULTILINE):
        name = FUNCTIONS.get(match.group(1))
        if name is None:
            continue
        try:
            parser = Parser(tokenize(source, match.end()))
            parser.pos = 1
            cases[name].append(parser.items(")"))
        except Skip:
            skipped += 1
    data = {
        "source": f"https://github.com/tdlib/td/blob/{commit.strip()}/test/message_entities.cpp"
    }
    lines = [f" {json.dumps(key)}: {json.dumps(value)}" for key, value in data.items()]
    for key, items in cases.items():
        body = ",\n".join("  " + json.dumps(item, ensure_ascii=False) for item in items)
        lines.append(f' "{key}": [\n{body}\n ]')
    output.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")
    print({key: len(value) for key, value in cases.items()}, "skipped:", skipped)


if __name__ == "__main__":
    main()
