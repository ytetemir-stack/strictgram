"""Files that travel between users and the bot."""

from __future__ import annotations

import mimetypes
import struct
from dataclasses import dataclass, field
from pathlib import PurePath

MAX_DOWNLOAD = 20 << 20
MAX_PHOTO = 10 << 20

# Bot API field -> (TDLib file type, directory in file_path, default file name)
KINDS = {
    "photo": ("Photo", "photos", "photo.jpg"),
    "document": ("Document", "documents", "file"),
    "audio": ("Audio", "music", "audio.mp3"),
    "voice": ("VoiceNote", "voice", "voice.oga"),
    "video": ("Video", "videos", "video.mp4"),
    "animation": ("Animation", "animations", "animation.mp4"),
    "video_note": ("VideoNote", "video_notes", "video_note.mp4"),
    "sticker": ("Sticker", "stickers", "sticker.webp"),
}


@dataclass
class File:
    """A stored file, addressed by file_id."""

    kind: str
    name: str
    mime: str
    data: bytes = field(repr=False)
    file_id: str
    unique_id: str
    path: str

    @property
    def size(self) -> int:
        return len(self.data)

    def api(self) -> dict[str, object]:
        """The fields that every Bot API file object has."""
        return {"file_id": self.file_id, "file_unique_id": self.unique_id, "file_size": self.size}


def guess_mime(name: str, default: str = "application/octet-stream") -> str:
    return mimetypes.guess_type(name)[0] or default


def extension(name: str) -> str:
    return PurePath(name).suffix


def image_size(data: bytes) -> tuple[int, int] | None:
    """Read the dimensions of a JPEG, PNG, GIF, WebP or BMP image from its header."""
    try:
        if data.startswith(b"\x89PNG\r\n\x1a\n") and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:2] == b"BM":
            width, height = struct.unpack("<ii", data[18:26])
            return width, abs(height)
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return _webp_size(data)
        if data[:2] == b"\xff\xd8":
            return _jpeg_size(data)
    except (struct.error, IndexError):
        pass
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    if data[12:16] == b"VP8 ":
        width, height = struct.unpack("<HH", data[26:30])
        return width & 0x3FFF, height & 0x3FFF
    if data[12:16] == b"VP8L":
        (bits,) = struct.unpack("<I", data[21:25])
        return (bits & 0x3FFF) + 1, (bits >> 14 & 0x3FFF) + 1
    if data[12:16] == b"VP8X":
        width = int.from_bytes(data[24:27], "little") + 1
        return width, int.from_bytes(data[27:30], "little") + 1
    return None


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    pos = 2
    while data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xFF:  # padding
            pos += 1
            continue
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
            return width, height
        pos += 2 + length
    return None


def photo_sizes(width: int, height: int) -> list[tuple[int, int]]:
    """The sizes Telegram makes of a photo: thumbnails, then the photo itself."""
    longest = max(width, height)
    limits = [limit for limit in (90, 320, 800) if limit < longest]
    sizes = []
    for limit in [*limits, min(longest, 1280)]:
        scale = limit / longest
        sizes.append((max(1, round(width * scale)), max(1, round(height * scale))))
    return sizes
