"""Synthetic PNG images: plain RGB fills, splits and blocky bitmap text (no image library).

Used by the tests and by the PEL-Bench vision set (``pel_core.bench.vision``): synthetic only,
never anyone's picture.
"""

from __future__ import annotations

import struct
import zlib

from pel_core.media.png import SIGNATURE

GLYPHS = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    " ": ["00000"] * 7,
}


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def encode(rows: list[list[tuple[int, int, int]]]) -> bytes:
    height, width = len(rows), len(rows[0])
    raw = b"".join(b"\x00" + b"".join(bytes(px) for px in row) for row in rows)
    return (
        SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def solid(width: int, height: int, colour: tuple[int, int, int]) -> bytes:
    return encode([[colour] * width for _ in range(height)])


def text_image(lines: list[str], scale: int = 6, margin: int = 24) -> bytes:
    """Black blocky capitals on white."""
    columns = max(len(line) for line in lines) * 6 * scale + 2 * margin
    rows_px = len(lines) * 9 * scale + 2 * margin
    white, black = (255, 255, 255), (0, 0, 0)
    canvas = [[white] * columns for _ in range(rows_px)]
    for line_number, line in enumerate(lines):
        for index, letter in enumerate(line):
            glyph = GLYPHS[letter]
            for gy, bits in enumerate(glyph):
                for gx, bit in enumerate(bits):
                    if bit != "1":
                        continue
                    for dy in range(scale):
                        for dx in range(scale):
                            y = margin + (line_number * 9 + gy) * scale + dy
                            x = margin + (index * 6 + gx) * scale + dx
                            canvas[y][x] = black
    return encode(canvas)


def split(width: int, height: int, left: tuple[int, int, int],
          right: tuple[int, int, int]) -> bytes:  # fmt: skip
    """Left half one colour, right half another."""
    half = width // 2
    return encode([[left] * half + [right] * (width - half) for _ in range(height)])
