"""ADR-0049: a JPEG is rebuilt without its metadata; only which way up it is survives."""

from __future__ import annotations

import struct

import pytest
from tests.jpegtools import BASELINE, PROGRESSIVE, SECRET, exif, segment, with_segments

from pel_core.media import MediaRefused, sanitize_jpeg


@pytest.mark.parametrize(("data", "size"), [(BASELINE, (232, 300)), (PROGRESSIVE, (110, 40))])
def test_a_clean_file_keeps_its_picture(data: bytes, size: tuple[int, int]) -> None:
    clean, info = sanitize_jpeg(data)
    assert ((info.width, info.height), info.components, info.turn) == (size, 3, 0)
    assert clean.startswith(b"\xff\xd8")
    assert clean.endswith(b"\xff\xd9")
    assert sanitize_jpeg(clean)[0] == clean


def test_place_device_thumbnail_comment_and_trailer_are_dropped() -> None:
    dirty = with_segments(
        BASELINE, exif(1), segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00" + SECRET),
        segment(0xE2, b"ICC_PROFILE\x00" + SECRET), segment(0xFE, SECRET),
        segment(0xEE, b"Adobe" + SECRET),  # not the fixed 12 bytes: dropped like the others
    ) + PROGRESSIVE + SECRET  # fmt: skip
    clean, _ = sanitize_jpeg(dirty)
    assert SECRET not in clean
    assert clean == sanitize_jpeg(BASELINE)[0]


@pytest.mark.parametrize("order", ["<", ">"])
@pytest.mark.parametrize(
    ("orientation", "turn"), [(1, 0), (3, 180), (6, 90), (8, 270), (5, 0), (99, 0)]
)
def test_only_the_orientation_is_kept(order: str, orientation: int, turn: int) -> None:
    clean, info = sanitize_jpeg(with_segments(BASELINE, exif(orientation, order)))
    assert info.turn == turn
    assert SECRET not in clean
    assert (b"Exif" in clean) is (turn != 0)
    assert sanitize_jpeg(clean)[1].turn == turn  # it survives storing


def frame(
    marker: int = 0xC0, depth: int = 8, height: int = 8, width: int = 8, parts: int = 3
) -> bytes:
    body = struct.pack(">BHHB", depth, height, width, parts) + b"\x01\x11\x00" * parts
    return segment(marker, body)


SCAN = segment(0xDA, b"\x01\x01\x00\x00\x3f\x00") + b"\x12\xff\x00\x34"
END = b"\xff\xd9"


@pytest.mark.parametrize(
    "data",
    [
        b"", b"GIF89a", b"\xff\xd8\xff", b"\xff\xd8" + END, BASELINE[:-2], BASELINE[:300],
        b"\xff\xd8" + SCAN + END,  # a scan before any header
        b"\xff\xd8" + frame() + END,  # no picture
        b"\xff\xd8" + frame() + frame() + SCAN + END,
        b"\xff\xd8" + frame(marker=0xC3) + SCAN + END,  # lossless
        b"\xff\xd8" + frame(marker=0xC9) + SCAN + END,  # arithmetic
        b"\xff\xd8" + frame(depth=12) + SCAN + END,
        b"\xff\xd8" + frame(parts=4) + SCAN + END,  # CMYK
        b"\xff\xd8" + frame(width=0) + SCAN + END,
        b"\xff\xd8" + frame(height=0) + SCAN + END,  # height given later (DNL)
        b"\xff\xd8" + frame(width=10_001) + SCAN + END,
        b"\xff\xd8" + frame(width=9_000, height=9_000) + SCAN + END,
        b"\xff\xd8" + frame(marker=0xC2) + SCAN * 65 + END,  # a scan bomb
        b"\xff\xd8" + segment(0xFE, b"") * 2_001 + frame() + SCAN + END,
        b"\xff\xd8\xff\xfe\x00\x01" + frame() + SCAN + END,  # a length below its own size
        b"\xff\xd8" + frame() + b"\x00" + SCAN + END,
    ],
)  # fmt: skip
def test_a_malformed_or_costly_file_is_refused(data: bytes) -> None:
    with pytest.raises(MediaRefused):
        sanitize_jpeg(data)


def test_broken_exif_is_no_orientation_and_no_error() -> None:
    whole = exif(6)
    for cut in range(6, 40):
        body = b"Exif\x00\x00" + whole[10 : 4 + cut]
        clean, _ = sanitize_jpeg(with_segments(BASELINE, segment(0xE1, body)))
        assert SECRET not in clean
    endless = b"Exif\x00\x00MM\x00*" + struct.pack(">IH", 8, 65535)
    assert sanitize_jpeg(with_segments(BASELINE, segment(0xE1, endless)))[1].turn == 0
