"""Exceptions raised by strictgram."""

from __future__ import annotations


class ApiError(Exception):
    """An error response, as the real Bot API would send it to the bot."""

    def __init__(self, code: int, description: str, *, retry_after: int | None = None) -> None:
        super().__init__(f"{code} {description}")
        self.code = code
        self.description = description
        self.retry_after = retry_after


def bad_request(message: str) -> ApiError:
    """Build a 400 error the way the Bot API server formats one.

    TDLib errors start with a capital letter ("Message is too long"); the Bot API
    server lowers it, unless the message is a constant such as BUTTON_DATA_INVALID.
    """
    second = message[1:2]
    if not (second == "_" or "A" <= second <= "Z"):
        message = message[:1].lower() + message[1:]
    return ApiError(400, f"Bad Request: {message}")


class StrictgramError(AssertionError):
    """The bot did not behave as the test expected."""
