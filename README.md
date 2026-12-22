# strictgram

![strictgram: a fake Telegram for bot tests that refuses bad requests](docs/media/cover-en.jpg)

[Русская версия](README.ru.md)

A local Telegram Bot API for end-to-end bot tests that refuses bad requests the way the real one
does. No token, no network, no changes in the bot.

Fakes usually accept whatever a bot sends. The tests pass, and then production answers
`Bad Request: can't parse entities` because somebody's name is `Alice <3`. strictgram checks
requests by rules taken from the source code of Telegram's Bot API server and TDLib, and answers
with the same error texts. If the bot catches the error and hides it, the test still fails.

```python
import sys


def test_balance(tg):
    with tg.run_bot([sys.executable, "bot.py"], env={"BOT_TOKEN": tg.token}):
        alice = tg.user("Alice <3")
        alice.start()
        balance = alice.expect("Balance: 0 ₸")
        assert balance.press("Refresh").answer().text == "Updated"
```

Every assertion here passes, and the bot has an error handler that swallows everything. The test
fails anyway:

```
strictgram.errors.StrictgramError: The bot would misbehave with the real Telegram:
  - sendMessage(text='Welcome, <b>Alice <3</b>!', parse_mode='HTML'): 400 Bad Request: can't parse entities: Unsupported start tag "3</b" at byte offset 18
  - editMessageText(text='Balance: 0 ₸', message_id='2'): 400 Bad Request: message is not modified: specified new message content and reply markup are exactly the same as a current content and reply markup of the message
```

`pytest --strictgram-report=reports` also saves the chat of each failed test as an HTML page:

<img src="docs/report.png" width="600" alt="A chat with two refused requests shown in red between the messages">

The bot and the test are in [docs/demo](docs/demo).

## Demo

[![Watch the video (32 s)](docs/media/strictgram-demo-en.gif)](docs/media/strictgram-demo-en.mp4)

[Watch the video (32 s)](docs/media/strictgram-demo-en.mp4)

<p>
  <a href="docs/media/pytest-en.jpg"><img src="docs/media/pytest-en.jpg" width="49%" alt="pytest output with two refused requests highlighted"></a>
  <a href="docs/media/fixed-en.jpg"><img src="docs/media/fixed-en.jpg" width="49%" alt="The corrected bot and a passing test"></a>
</p>

<sub>The code, the pytest output and the report are real, from <a href="docs/demo">docs/demo</a>; the windows around them are drawn, waiting is cut and paths are shortened. The cover shows an abridged output. The user and the bot are made up.</sub>

## Install

Python 3.11 or newer, no dependencies. The package is not on PyPI, so install it from a copy of
this repository:

```
pip install /path/to/strictgram
```

The pytest plugin with the `tg` fixture is enabled automatically.

## Running a bot

```python
# A program. It may call api.telegram.org as usual: requests are redirected inside its process.
tg.run_bot([sys.executable, "bot.py"], env={"BOT_TOKEN": tg.token})

# A program that takes the server address from its settings, in any language.
tg.run_bot(["./bot"], env={"API_URL": tg.url}, redirect=False)

# A coroutine in the test process, when you want to patch something, such as an LLM call.
tg.run_bot(my_bot.main)
```

Redirection works for Python bots that use httpx, aiohttp or requests, which covers
python-telegram-bot, aiogram and pyTelegramBotAPI. A coroutine is not redirected, so give it the
address yourself: `base_url=tg.base_url, base_file_url=tg.base_file_url` for python-telegram-bot,
`TelegramAPIServer.from_base(tg.url)` for aiogram.

## Writing tests

| The user does | The test checks |
| --- | --- |
| `alice.start("payload")`, `alice.send("text")` | `alice.expect("text")`, also a regular expression or `kind="document"` |
| `message.press("Label")`, `alice.press("Label")` | `press.answer().text`, `.show_alert` |
| `send_photo`, `send_album`, `send_document`, `send_voice`, `send_audio`, `send_video` | `message.file.data`, `.file.name` |
| `send_location`, `send_contact` | `message.formats`, `.labels`, `.keyboard`, `.reply_to` |
| `alice.edit(message, "text")` | `alice.expect_edit("text", of=message)`, `message.refresh()` |
| `alice.block()`, `alice.unblock()` | `expect_deleted`, `expect_action`, `expect_reaction`, `expect_silence` |

Expectations wait for up to 5 seconds (`strictgram_timeout` in the pytest settings), so tests do
not need `sleep`. A message is a snapshot of what the user saw; `refresh()` gives its current state.
When something does not arrive, the error lists what the bot did instead and its last output.

Wait for each reply before the next step, as a person would. aiogram handles updates in parallel,
and two messages sent at once can be processed in any order.

Bad days can be staged:

```python
tg.flood("sendMessage", retry_after=1)  # 429 Too Many Requests
tg.fail_next("sendPhoto", 500, "Internal Server Error")
tg.expect_error("bot was blocked by the user")  # this refusal is expected
```

There are two complete examples: a [shop on python-telegram-bot](examples/shop_ptb) and
[notes on aiogram](examples/notes_aiogram).

## How strict it is

[docs/RULES.md](docs/RULES.md) lists the rules with their sources. HTML and Markdown parsing is a
port of TDLib's code and passes the cases extracted from TDLib's own tests. Some rules live only
in Telegram's closed servers; they are marked, and none of the rules were compared with live
Telegram.

48 methods are supported, in private chats. Groups, channels, webhooks, payments, polls and inline
mode are not, and a call to them fails with `501 strictgram does not support …`.

## Other tools

Compared by reading their code and documentation in December 2026, not by running them.

| Tool | What it is | Difference |
| --- | --- | --- |
| [tgmock](https://github.com/azdaev/tgmock) | Fake server with a pytest plugin | Does not check texts, markup or keyboards; bots cannot download files |
| [telegym](https://github.com/kolomiichenko/telegym) | Load testing with k6 | Built for thousands of users; "the mock does not reject no-op edits" |
| [telegram-mock-ai](https://github.com/skrashevich/telegram-mock-ai) | Fake server where an LLM plays the users | Checks length and missing parameters, not formatting; supports groups |
| [telegram-test-api](https://github.com/jehy/telegram-test-api) | Fake server for Node.js | Does not check formatting |
| [tgintegration](https://github.com/JosXa/tgintegration) | Tests through a real account | The real Telegram, so it needs an account and a network |

## Development

```
pip install -e . --group dev
pytest -n auto
ruff check . && ruff format --check . && mypy
```

## License

MIT. The code ported from TDLib and the Bot API server is under the Boost Software License, see
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). This project is not affiliated with Telegram.
