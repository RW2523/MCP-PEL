"""MP4 check for generated videos (W3, ADR-0038).

Videos are made only by MCP-PEL's own ComfyUI from a reviewed template (never uploaded), but the
bytes are still checked before they become an artifact: a well-formed ISO base media file whose
top-level boxes tile the whole file exactly, with a known brand, one ``moov`` and media data, and
no box type outside a short list (so nothing extra rides along, such as an embedded prompt in a
``meta``/``udta`` box, which ``--disable-metadata`` already prevents).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from pel_core.media.png import MediaRefused

MAX_VIDEO_BYTES = 16 * 1024 * 1024
BRANDS = frozenset({b"isom", b"iso2", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V "})
TOP_LEVEL = frozenset({b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"})


@dataclass(frozen=True)
class Mp4Info:
    brand: str
    boxes: tuple[str, ...]


def check_mp4(data: bytes) -> Mp4Info:
    if len(data) > MAX_VIDEO_BYTES:
        raise MediaRefused("too_large")
    if len(data) < 16 or data[4:8] != b"ftyp":
        raise MediaRefused("not_mp4")
    boxes: list[bytes] = []
    at = 0
    while at < len(data):
        if at + 8 > len(data):
            raise MediaRefused("truncated")
        size, kind = struct.unpack(">I4s", data[at : at + 8])
        header = 8
        if size == 1:  # a 64-bit size follows
            if at + 16 > len(data):
                raise MediaRefused("truncated")
            (size,) = struct.unpack(">Q", data[at + 8 : at + 16])
            header = 16
        elif size == 0:  # the box runs to the end of the file
            size = len(data) - at
        if size < header or at + size > len(data):
            raise MediaRefused("truncated")
        if kind not in TOP_LEVEL:
            raise MediaRefused("unexpected_box")
        boxes.append(kind)
        at += size
    brand = data[8:12]
    if brand not in BRANDS:
        raise MediaRefused("unknown_brand")
    if boxes[0] != b"ftyp" or boxes.count(b"moov") != 1 or b"mdat" not in boxes:
        raise MediaRefused("not_mp4")
    return Mp4Info(brand.decode("ascii").strip(), tuple(b.decode("ascii") for b in boxes))
