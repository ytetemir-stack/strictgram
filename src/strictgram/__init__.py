"""A local Telegram Bot API for end-to-end bot tests, as strict as the real one."""

from .client import Answer, Button, Format, Message, Press, User
from .errors import StrictgramError
from .fake import FakeTelegram
from .media import File
from .methods import supported_methods

__all__ = [
    "Answer",
    "Button",
    "FakeTelegram",
    "File",
    "Format",
    "Message",
    "Press",
    "StrictgramError",
    "User",
    "supported_methods",
]
__version__ = "0.1.0"
