"""Refuse a photo from its header before OpenCV allocates the decoded frame.

OpenCV's default pixel cap is large enough that a few megabytes of PNG can
decode to gigabytes. Scan routes call this first and never hand oversized or
unknown bytes to imdecode.
"""
from __future__ import annotations

MAX_PIXELS = 50_000_000
MAX_SIDE = 12_000

_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_JPEG_SOF = frozenset({
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
})


def image_size(data: bytes) -> tuple[int, int] | None:
    """Width and height from the header, or None when the format is not one we read."""
    if not data:
        return None
    if data.startswith(_PNG_SIG):
        return _png_size(data)
    if data.startswith(b"\xff\xd8"):
        return _jpeg_size(data)
    if data.startswith(b"RIFF") and len(data) >= 12 and data[8:12] == b"WEBP":
        return _webp_size(data)
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return _gif_size(data)
    if data.startswith(b"BM"):
        return _bmp_size(data)
    return None


def image_too_large(data: bytes) -> bool:
    """True when the photo must not be decoded: unknown format, or over the pixel cap."""
    size = image_size(data)
    if size is None:
        return True
    width, height = size
    if width <= 0 or height <= 0:
        return True
    if width > MAX_SIDE or height > MAX_SIDE:
        return True
    return width * height > MAX_PIXELS


def refusal(data: bytes) -> str | None:
    """'too_large', 'unreadable', or None when the header is within the cap."""
    size = image_size(data)
    if size is None:
        return "unreadable"
    width, height = size
    if width <= 0 or height <= 0:
        return "unreadable"
    if width > MAX_SIDE or height > MAX_SIDE or width * height > MAX_PIXELS:
        return "too_large"
    return None


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24:
        return None
    if data[12:16] != b"IHDR":
        return None
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    return width, height


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    i = 2
    n = len(data)
    while i + 3 < n:
        if data[i] != 0xFF:
            return None
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return None
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 1 >= n:
            return None
        seglen = int.from_bytes(data[i:i + 2], "big")
        if seglen < 2 or i + seglen > n:
            return None
        if marker in _JPEG_SOF:
            if seglen < 7:
                return None
            height = int.from_bytes(data[i + 3:i + 5], "big")
            width = int.from_bytes(data[i + 5:i + 7], "big")
            return width, height
        if marker == 0xDA:
            return None
        i += seglen
    return None


def _webp_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 20:
        return None
    kind = data[12:16]
    payload = 20
    if kind == b"VP8X":
        if len(data) < 30:
            return None
        width = 1 + int.from_bytes(data[24:27], "little")
        height = 1 + int.from_bytes(data[27:30], "little")
        return width, height
    if kind == b"VP8L":
        if len(data) < 25 or data[20] != 0x2F:
            return None
        bits = int.from_bytes(data[21:25], "little")
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        return width, height
    if kind == b"VP8 ":
        if len(data) < 30:
            return None
        # Lossy frame: 3-byte tag, start code 9d 01 2a, then 14-bit width and height.
        start = payload + 3
        if data[start:start + 3] != b"\x9d\x01\x2a":
            return None
        width = int.from_bytes(data[start + 3:start + 5], "little") & 0x3FFF
        height = int.from_bytes(data[start + 5:start + 7], "little") & 0x3FFF
        return width, height
    return None


def _gif_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 10:
        return None
    width = int.from_bytes(data[6:8], "little")
    height = int.from_bytes(data[8:10], "little")
    return width, height


def _bmp_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 26:
        return None
    width = int.from_bytes(data[18:22], "little", signed=True)
    height = int.from_bytes(data[22:26], "little", signed=True)
    return width, abs(height)
