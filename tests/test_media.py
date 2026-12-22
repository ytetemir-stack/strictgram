from __future__ import annotations

import struct

import pytest

from strictgram.client import PIXEL
from strictgram.media import image_size, photo_sizes

JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
    + bytes(9)
    + b"\xff\xff\xc2\x00\x11\x08"
    + struct.pack(">HH", 480, 640)
    + bytes(10)
)
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8X" + bytes(8) + b"\x7f\x02\x00\xdf\x01\x00"


@pytest.mark.parametrize(
    ("data", "size"),
    [
        (PIXEL, (2, 2)),
        (JPEG, (640, 480)),
        (WEBP, (640, 480)),
        (b"GIF89a\x80\x02\xe0\x01", (640, 480)),
        (b"\xff\xd8\xff", None),
        (b"%PDF-1.7", None),
        (b"", None),
    ],
)
def test_image_size(data, size):
    assert image_size(data) == size


def test_photo_sizes():
    assert photo_sizes(50, 40) == [(50, 40)]
    assert photo_sizes(4000, 2000) == [(90, 45), (320, 160), (800, 400), (1280, 640)]
