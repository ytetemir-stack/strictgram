# strictgram

![strictgram: поддельный Telegram для тестов ботов, который отклоняет плохие запросы](docs/media/cover-ru.jpg)

[English version](README.md)

Локальный Telegram Bot API для сквозных тестов ботов, который отклоняет плохие запросы так же, как
настоящий. Без токена, без сети и без правок в боте.

Обычно поддельные серверы принимают всё, что пришлёт бот. Тесты проходят, а потом в продакшене
приходит `Bad Request: can't parse entities`, потому что кого-то зовут `Alice <3`. strictgram
проверяет запросы по правилам из исходного кода сервера Bot API и TDLib и отвечает теми же текстами
ошибок. Если бот поймал ошибку и промолчал, тест всё равно упадёт.

```python
import sys


def test_balance(tg):
    with tg.run_bot([sys.executable, "bot.py"], env={"BOT_TOKEN": tg.token}):
        alice = tg.user("Alice <3")
        alice.start()
        balance = alice.expect("Balance: 0 ₸")
        assert balance.press("Refresh").answer().text == "Updated"
```

Здесь выполняются все проверки, а обработчик ошибок в боте глотает всё подряд. Тест всё равно падает:

```
strictgram.errors.StrictgramError: The bot would misbehave with the real Telegram:
  - sendMessage(text='Welcome, <b>Alice <3</b>!', parse_mode='HTML'): 400 Bad Request: can't parse entities: Unsupported start tag "3</b" at byte offset 18
  - editMessageText(text='Balance: 0 ₸', message_id='2'): 400 Bad Request: message is not modified: specified new message content and reply markup are exactly the same as a current content and reply markup of the message
```

С ключом `pytest --strictgram-report=reports` переписка каждого упавшего теста сохраняется как
HTML-страница:

<img src="docs/report.png" width="600" alt="Переписка, в которой два отклонённых запроса выделены красным">

Бот и тест из примера лежат в [docs/demo](docs/demo).

## Демо

[![Смотреть видео (32 с)](docs/media/strictgram-demo-ru.gif)](docs/media/strictgram-demo-ru.mp4)

[Смотреть видео (32 с)](docs/media/strictgram-demo-ru.mp4)

<p>
  <a href="docs/media/pytest-ru.jpg"><img src="docs/media/pytest-ru.jpg" width="49%" alt="Вывод pytest, выделены два отклонённых запроса"></a>
  <a href="docs/media/fixed-ru.jpg"><img src="docs/media/fixed-ru.jpg" width="49%" alt="Исправленный бот и прошедший тест"></a>
</p>

<sub>Код, вывод pytest и отчёт настоящие, из <a href="docs/demo">docs/demo</a>; окна вокруг них нарисованы, ожидание вырезано, пути сокращены. На обложке вывод сокращён. Пользователь и бот придуманы.</sub>

## Установка

Нужен Python 3.11 или новее, зависимостей нет. На PyPI пакета нет, ставится из копии репозитория:

```
pip install /path/to/strictgram
```

Плагин pytest с фикстурой `tg` подключается сам.

## Запуск бота

```python
# Программа. Бот может обращаться к api.telegram.org: запросы перенаправляются внутри процесса.
tg.run_bot([sys.executable, "bot.py"], env={"BOT_TOKEN": tg.token})

# Программа на любом языке, которая берёт адрес сервера из настроек.
tg.run_bot(["./bot"], env={"API_URL": tg.url}, redirect=False)

# Корутина в процессе теста, если нужно что-то подменить, например вызов LLM.
tg.run_bot(my_bot.main)
```

Перенаправление работает для ботов на Python, которые используют httpx, aiohttp или requests. Это
python-telegram-bot, aiogram и pyTelegramBotAPI. Для корутины перенаправления нет, адрес нужно
передать самому: `base_url=tg.base_url, base_file_url=tg.base_file_url` в python-telegram-bot,
`TelegramAPIServer.from_base(tg.url)` в aiogram.

## Как писать тесты

| Пользователь | Тест проверяет |
| --- | --- |
| `alice.start("payload")`, `alice.send("text")` | `alice.expect("text")`, можно регулярное выражение или `kind="document"` |
| `message.press("Label")`, `alice.press("Label")` | `press.answer().text`, `.show_alert` |
| `send_photo`, `send_album`, `send_document`, `send_voice`, `send_audio`, `send_video` | `message.file.data`, `.file.name` |
| `send_location`, `send_contact` | `message.formats`, `.labels`, `.keyboard`, `.reply_to` |
| `alice.edit(message, "text")` | `alice.expect_edit("text", of=message)`, `message.refresh()` |
| `alice.block()`, `alice.unblock()` | `expect_deleted`, `expect_action`, `expect_reaction`, `expect_silence` |

Проверки сами ждут до 5 секунд (`strictgram_timeout` в настройках pytest), поэтому `sleep` не нужен.
Сообщение хранит то, что увидел пользователь; текущее состояние даёт `refresh()`. Если ответ не
пришёл, в ошибке видно, что бот сделал вместо этого и что он вывел в консоль.

Перед следующим шагом дождитесь ответа, как сделал бы человек. aiogram обрабатывает обновления
параллельно, и два сообщения подряд могут обработаться в любом порядке.

Сбои можно устроить нарочно:

```python
tg.flood("sendMessage", retry_after=1)  # 429 Too Many Requests
tg.fail_next("sendPhoto", 500, "Internal Server Error")
tg.expect_error("bot was blocked by the user")  # этот отказ ожидаем
```

Есть два полных примера: [магазин на python-telegram-bot](examples/shop_ptb) и
[заметки на aiogram](examples/notes_aiogram).

## Насколько он строгий

Правила и их источники перечислены в [docs/RULES.md](docs/RULES.md) (на английском). Разбор HTML и
Markdown перенесён из кода TDLib и проходит примеры, извлечённые из тестов самой TDLib. Часть правил
есть только на закрытых серверах Telegram, они помечены. С живым Telegram правила не сверялись.

Поддерживаются 48 методов в личных чатах. Групп, каналов, вебхуков, платежей, опросов и
inline-режима нет, такой вызов завершается ошибкой `501 strictgram does not support …`.

## Похожие инструменты

Сравнение сделано в декабре 2026 года по коду и документации, без запуска.

| Инструмент | Что это | Отличие |
| --- | --- | --- |
| [tgmock](https://github.com/azdaev/tgmock) | Поддельный сервер с плагином pytest | Не проверяет тексты, разметку и клавиатуры; бот не может скачать файл |
| [telegym](https://github.com/kolomiichenko/telegym) | Нагрузочные тесты на k6 | Рассчитан на тысячи пользователей; правку без изменений принимает |
| [telegram-mock-ai](https://github.com/skrashevich/telegram-mock-ai) | Поддельный сервер, где за людей пишет LLM | Проверяет длину и обязательные параметры, но не разметку; умеет группы |
| [telegram-test-api](https://github.com/jehy/telegram-test-api) | Поддельный сервер для Node.js | Не проверяет разметку |
| [tgintegration](https://github.com/JosXa/tgintegration) | Тесты через настоящий аккаунт | Настоящий Telegram, поэтому нужны аккаунт и сеть |

## Разработка

```
pip install -e . --group dev
pytest -n auto
ruff check . && ruff format --check . && mypy
```

## Лицензия

MIT. Код, перенесённый из TDLib и сервера Bot API, остаётся под Boost Software License, см.
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md). Проект не связан с Telegram.
