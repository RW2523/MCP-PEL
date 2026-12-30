"""JPEG ingress check, pure Python (no image library); ADR-0049.

Accepts one 8-bit baseline or progressive JPEG, grey or three colours, and returns a rebuilt copy
holding only what is needed to decode it. Every application segment (EXIF with its place and
device, ICC, XMP, thumbnails) and comment is dropped, and so is anything after the end marker
(phones append further images there). One fact is kept from EXIF: which way up the picture is,
written back as a segment made here. The image data itself is not decoded here; a confined step
does that.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from pel_core.media.png import MediaRefused

JPEG = "image/jpeg"
SCANS = frozenset({"image/png", JPEG})
"""Pictures of pages that ``analyze_document`` reads with the vision model."""
MAX_SIDE = 10_000
MAX_PIXELS = 50_000_000
MAX_SEGMENTS = 2_000
MAX_SCANS = 64
"""A progressive file with very many scans is a known way to make a decoder work for minutes."""
_FRAMES = frozenset({0xC0, 0xC1, 0xC2})  # baseline, extended, progressive (Huffman)
_TABLES = frozenset({0xDB, 0xC4, 0xDD})  # quantisation, Huffman, restart interval
TURNS = {3: 180, 6: 90, 8: 270}
"""EXIF orientation -> degrees clockwise to turn it upright. Mirrored ones are left as they are."""


@dataclass(frozen=True)
class JpegInfo:
    width: int
    height: int
    components: int
    turn: int
    """Degrees clockwise that make it upright: 0, 90, 180 or 270."""


def _orientation(body: bytes) -> int:
    """The orientation in an EXIF segment's first directory; 1 when absent or malformed."""
    if not body.startswith(b"Exif\x00\x00"):
        return 1
    tiff = body[6:]
    order = {b"II*\x00": "<", b"MM\x00*": ">"}.get(tiff[:4])
    if order is None or len(tiff) < 8:
        return 1
    (start,) = struct.unpack(f"{order}I", tiff[4:8])
    if start + 2 > len(tiff):
        return 1
    (entries,) = struct.unpack(f"{order}H", tiff[start : start + 2])
    for index in range(min(entries, 100)):
        entry = tiff[start + 2 + 12 * index : start + 14 + 12 * index]
        if len(entry) < 12:
            return 1
        tag, kind, count, value = struct.unpack(f"{order}HHIH", entry[:10])
        if tag == 0x0112:
            return int(value) if kind == 3 and count == 1 else 1
    return 1


def _upright(orientation: int) -> bytes:
    """An EXIF segment that says the orientation and nothing else."""
    tiff = b"MM\x00*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, orientation, 0, 0)
    body = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body


def sanitize_jpeg(data: bytes) -> tuple[bytes, JpegInfo]:
    if not data.startswith(b"\xff\xd8\xff"):
        raise MediaRefused("not_jpeg")
    position, scans, orientation = 2, 0, 1
    kept: list[bytes] = []
    frame: tuple[int, int, int] | None = None
    for _ in range(MAX_SEGMENTS):
        if position + 2 > len(data) or data[position] != 0xFF:
            raise MediaRefused("truncated")
        while position + 1 < len(data) and data[position + 1] == 0xFF:
            position += 1  # fill bytes
        if position + 2 > len(data):
            raise MediaRefused("truncated")
        marker = data[position + 1]
        if marker == 0xD9:  # the end; whatever follows is dropped
            break
        if position + 4 > len(data):
            raise MediaRefused("truncated")
        (length,) = struct.unpack(">H", data[position + 2 : position + 4])
        end = position + 2 + length
        if length < 2 or end > len(data):
            raise MediaRefused("truncated")
        body = data[position + 4 : end]
        segment = bytes((0xFF, marker)) + data[position + 2 : end]
        position = end
        if marker in _FRAMES:
            if frame is not None or len(body) < 6:
                raise MediaRefused("bad_header")
            depth, height, width, components = struct.unpack(">BHHB", body[:6])
            if depth != 8 or components not in (1, 3) or len(body) != 6 + 3 * components:
                raise MediaRefused("unsupported_jpeg")
            if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
                raise MediaRefused("dimensions")
            if width * height > MAX_PIXELS:
                raise MediaRefused("dimensions")
            frame = (width, height, components)
            kept.append(segment)
        elif marker in _TABLES:
            kept.append(segment)
        elif marker == 0xDA:
            if frame is None:
                raise MediaRefused("no_header")
            scans += 1
            if scans > MAX_SCANS:
                raise MediaRefused("too_many_scans")
            begin = position
            while True:  # entropy-coded data up to the next real marker
                position = data.find(b"\xff", position)
                if position < 0 or position + 1 >= len(data):
                    raise MediaRefused("truncated")
                if data[position + 1] == 0 or 0xD0 <= data[position + 1] <= 0xD7:
                    position += 2
                    continue
                break
            kept.append(segment + data[begin:position])
        elif marker == 0xE1:
            if orientation == 1:
                orientation = _orientation(body)
        elif marker == 0xEE and body[:5] == b"Adobe" and len(body) == 12:
            kept.append(segment)  # how the three colours are coded; it holds nothing else
        elif 0xE0 <= marker <= 0xEF or marker == 0xFE:
            continue
        else:  # arithmetic, lossless, hierarchical, or not a segment at all
            raise MediaRefused("unsupported_jpeg")
    else:
        raise MediaRefused("too_many_segments")
    if frame is None or not scans:
        raise MediaRefused("truncated")
    turn = TURNS.get(orientation, 0)
    head = _upright(orientation) if turn else b""
    return b"\xff\xd8" + head + b"".join(kept) + b"\xff\xd9", JpegInfo(*frame, turn)
