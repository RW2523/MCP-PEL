"""WAV ingress check, pure Python (ADR-0050).

Accepts one uncompressed 16-bit PCM WAV file, mono or stereo, and returns a rebuilt copy that holds
only the format and the samples: every other chunk (titles, artists, locations, cue points,
broadcast metadata) is dropped, so nothing hidden beside the sound is stored. No other sound
format is read here: the workspace turns what a browser can play into WAV before it is sent.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from pel_core.media.png import MediaRefused

WAV = "audio/wav"
MIN_RATE, MAX_RATE = 8_000, 48_000
MAX_CHUNKS = 1_000
PCM, EXTENSIBLE = 1, 0xFFFE
_PCM_SUBTYPE = b"\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"


@dataclass(frozen=True)
class WavInfo:
    rate: int
    channels: int
    frames: int
    dropped_chunks: int = 0

    @property
    def seconds(self) -> float:
        return self.frames / self.rate


def build_wav(samples: bytes, rate: int, channels: int = 1) -> bytes:
    """A plain 16-bit PCM WAV file around little-endian samples."""
    block = 2 * channels
    head = struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + len(samples), b"WAVE", b"fmt ", 16, PCM,
                       channels, rate, rate * block, block, 16, b"data", len(samples))  # fmt: skip
    return head + samples


def samples_of(clean: bytes) -> bytes:
    """The samples of a file that ``check_wav`` (or ``build_wav``) made: its header is 44 bytes."""
    return clean[44:]


def check_wav(data: bytes) -> tuple[bytes, WavInfo]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise MediaRefused("not_wav")
    (declared,) = struct.unpack("<I", data[4:8])
    if declared + 8 != len(data):
        raise MediaRefused("truncated" if declared + 8 > len(data) else "trailing_data")
    at, dropped = 12, 0
    layout: tuple[int, int] | None = None
    samples: bytes | None = None
    for _ in range(MAX_CHUNKS):
        if at == len(data):
            break
        if at + 8 > len(data):
            raise MediaRefused("truncated")
        kind, size = struct.unpack("<4sI", data[at : at + 8])
        end = at + 8 + size
        if end > len(data):
            raise MediaRefused("truncated")
        body = data[at + 8 : end]
        if kind == b"fmt ":
            if layout is not None or samples is not None:
                raise MediaRefused("bad_chunk")
            layout = _layout(body)
        elif kind == b"data":
            if layout is None or samples is not None:
                raise MediaRefused("bad_chunk")
            samples = body
        else:
            dropped += 1
        at = min(end + (size & 1), len(data))  # chunks are padded to an even length
    else:
        raise MediaRefused("too_many_chunks")
    if layout is None or samples is None:
        raise MediaRefused("no_sound")
    rate, channels = layout
    frames, rest = divmod(len(samples), 2 * channels)
    if rest or not frames:
        raise MediaRefused("truncated" if rest else "no_sound")
    info = WavInfo(rate, channels, frames, dropped)
    return build_wav(samples, rate, channels), info


def _layout(body: bytes) -> tuple[int, int]:
    if len(body) < 16:
        raise MediaRefused("bad_header")
    form, channels, rate, per_second, block, bits = struct.unpack("<HHIIHH", body[:16])
    if form == EXTENSIBLE:
        if len(body) < 40 or body[24:40] != _PCM_SUBTYPE:
            raise MediaRefused("compressed")
    elif form != PCM:
        raise MediaRefused("compressed")
    if bits != 16 or channels not in (1, 2) or not MIN_RATE <= rate <= MAX_RATE:
        raise MediaRefused("bad_header")
    if block != 2 * channels or per_second != rate * block:
        raise MediaRefused("bad_header")
    return rate, channels
