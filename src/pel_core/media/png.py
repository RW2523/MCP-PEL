"""PNG ingress check, pure Python (no image library).

Accepts a single still PNG and returns a rebuilt copy holding only the chunks needed to show it:
every chunk's CRC is checked, the header is validated (dimensions, bit depth, colour type),
animated PNGs are refused, and every metadata chunk (text, EXIF, timestamps, ICC profiles,
private chunks) is dropped, so nothing hidden in metadata is stored or reaches a model.
The image data itself is not decoded here; the model server decodes it inside its own sandbox.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_DIMENSION = 4096
MAX_CHUNKS = 10_000
KEEP = frozenset({b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"pHYs"})
"""Chunks needed to display the image. Everything else is dropped."""
ANIMATION = frozenset({b"acTL", b"fcTL", b"fdAT"})
_VALID_DEPTHS = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8}, 4: {8, 16}, 6: {8, 16}}


class MediaRefused(ValueError):
    """The media is not acceptable. Carries a fixed reason code only."""


@dataclass(frozen=True)
class PngInfo:
    width: int
    height: int
    dropped_chunks: int


def sanitize_png(data: bytes) -> tuple[bytes, PngInfo]:
    if not data.startswith(SIGNATURE):
        raise MediaRefused("not_png")
    position = len(SIGNATURE)
    kept: list[bytes] = []
    dropped = 0
    seen_header = seen_end = seen_data = False
    width = height = 0
    for _ in range(MAX_CHUNKS):
        if position + 8 > len(data):
            raise MediaRefused("truncated")
        length, kind = struct.unpack(">I4s", data[position : position + 8])
        body_end = position + 8 + length
        if length > 2**31 - 1 or body_end + 4 > len(data):
            raise MediaRefused("truncated")
        body = data[position + 8 : body_end]
        (crc,) = struct.unpack(">I", data[body_end : body_end + 4])
        if zlib.crc32(kind + body) & 0xFFFFFFFF != crc:
            raise MediaRefused("bad_checksum")
        if not kind.isalpha():
            raise MediaRefused("bad_chunk")
        if not seen_header:
            if kind != b"IHDR" or length != 13:
                raise MediaRefused("no_header")
            width, height, depth, colour, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", body
            )
            if not (0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION):
                raise MediaRefused("dimensions")
            if depth not in _VALID_DEPTHS.get(colour, set()):
                raise MediaRefused("bad_header")
            if compression != 0 or filtering != 0 or interlace not in (0, 1):
                raise MediaRefused("bad_header")
            seen_header = True
        elif kind == b"IHDR":
            raise MediaRefused("bad_chunk")
        if kind in ANIMATION:
            raise MediaRefused("animated")
        if kind == b"IDAT":
            seen_data = True
        if kind in KEEP:
            kept.append(data[position : body_end + 4])
        else:
            dropped += 1
        position = body_end + 4
        if kind == b"IEND":
            seen_end = True
            break
    if not (seen_end and seen_data):
        raise MediaRefused("truncated")
    if position != len(data):
        raise MediaRefused("trailing_data")
    return SIGNATURE + b"".join(kept), PngInfo(width, height, dropped)
