# What strictgram refuses

Error texts are copied from the open source code of the
[Bot API server](https://github.com/tdlib/telegram-bot-api) (commit `5df614c`, 2026-11-22) and
[TDLib](https://github.com/tdlib/td) (commit `efc8bd0`, 2026-12-21). All of them are sent as
`400 Bad Request: …` unless another code is given. The server makes the first letter of a
message lowercase, and so does strictgram.

## Text

| When | Error | Source |
| --- | --- | --- |
| No text | `message text is empty` | Bot API server |
| Only spaces or empty tags | `text must be non-empty` | TDLib |
| Over 4096 characters after formatting is parsed | `message is too long` | TDLib |
| Over 1024 characters in a caption | `message caption is too long` | TDLib |
| Over 32768 bytes | `text is too long` | Bot API server |
| Broken HTML or Markdown | `can't parse entities: …` with the byte offset | TDLib |
| Unknown `parse_mode` | `unsupported parse_mode` | Bot API server |

The limit counts characters (code points), not UTF-16 units, and markup does not count.

HTML, MarkdownV2 and the old Markdown are ports of TDLib's parsers. They pass the cases that
could be extracted from TDLib's own tests, see `tools/extract_td_tests.py`. Test calls that are
built in loops or from variables were skipped (39 of them).

## Keyboards

| When | Error | Source |
| --- | --- | --- |
| Inline button without an action | `can't parse InlineKeyboardButton: Text buttons are not allowed in the inline keyboard` | Bot API server |
| `callback_data` over 64 bytes | `BUTTON_DATA_INVALID` | closed server |
| Bad link in a button | `inline keyboard button URL '…' is invalid: …` | TDLib |
| Web App link that is not HTTPS | the same with the reason | TDLib |
| Reply keyboard in an edit | `inline keyboard expected` | TDLib |

Buttons without a label are silently dropped, as TDLib does.

## Editing, deleting, replying

| When | Error | Source |
| --- | --- | --- |
| Nothing changes | `message is not modified: …` | Bot API server |
| No such message | `message to edit not found`, also `delete`, `copy`, `forward`, `pin`… | Bot API server |
| The message to reply to is gone | `message to be replied not found` | Bot API server |
| Somebody else's message, a forward, or a message with a reply keyboard | `message can't be edited` | TDLib |
| `editMessageText` on a photo | `there is no text in the message to edit` | TDLib |
| `editMessageCaption` on a text | `there is no caption in the message to edit` | TDLib |

An edit without `reply_markup` removes the inline keyboard. That is not an error, but it is a
common surprise, and `message.refresh().keyboard` shows it.

## Files

| When | Error | Source |
| --- | --- | --- |
| No file | `there is no photo in the request` | Bot API server |
| Empty file | `file must be non-empty` | TDLib |
| Photo over 10 MB | `file of size … bytes is too big for a photo; …` | TDLib |
| Photo that is not an image | `IMAGE_PROCESS_FAILED` | closed server |
| Photo sides over 10000 in total, or a ratio over 20 | `PHOTO_INVALID_DIMENSIONS` | closed server |
| `file_id` of another type | `can't use file of type … as …` | TDLib |
| Unknown `file_id` | `wrong remote file identifier specified: …` | TDLib |
| `getFile` for a file over 20 MB | `file is too big` | Bot API server |
| Request over 50 MB | 413 `Request Entity Too Large` | closed server |
| Album over 10 items | `too many messages to send as an album` | TDLib |
| Documents or audio mixed with other types | `… can't be mixed with other media types` | TDLib |

## People and callbacks

| When | Error | Source |
| --- | --- | --- |
| Unknown chat | `chat not found` | Bot API server |
| The user never started the bot | 403 `bot can't initiate conversation with a user` | TDLib |
| The user blocked the bot | 403 `bot was blocked by the user` | Bot API server |
| Unknown callback query | `query is too old and response timeout expired or query ID is invalid` | Bot API server |
| Callback answer over 200 characters | `MESSAGE_TOO_LONG` | closed server |
| Reaction outside the list | `REACTION_INVALID` | closed server |
| Several reactions | `REACTIONS_TOO_MANY` | closed server |
| Two copies of the bot | 409 `Conflict: terminated by other getUpdates request; …` | Bot API server |

At the end of a test strictgram also reports buttons that were never answered with
`answerCallbackQuery`. Telegram does not call this an error, but the user sees a spinner.

## Bot settings

`BOT_COMMAND_INVALID`, `BOT_COMMAND_DESCRIPTION_INVALID`, `BOT_COMMANDS_TOO_MUCH` and
`…_TOO_LONG` for the name and descriptions come from the closed server.

## About the "closed server"

Telegram's main servers are not open source. Rules marked "closed server" follow the documented
limits and commonly reported errors. Neither they nor the rest were compared with live Telegram.

## Known simplifications

- Links in plain text are found with a simpler rule than in TDLib: a scheme or a common
  top-level domain.
- All sizes of a photo are served with the bytes of the original.
- There are no rate limits. Use `tg.flood("sendMessage", retry_after=1)` to test how the bot
  handles 429.
- A second `answerCallbackQuery` for the same query succeeds.
- Private chats only. Groups, channels, webhooks, payments, polls and inline mode answer
  `501 strictgram does not support …`, so a missing feature cannot look like a passed test.
