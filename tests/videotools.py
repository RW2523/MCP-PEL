"""Small made-up videos for tests, drawn with the system's ffmpeg (ADR-0051)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

FFMPEG = "/usr/bin/ffmpeg"
INSTALLED = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
HIDDEN = "Jane-at-home"


def run(*arguments: str) -> None:
    command = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *arguments]
    subprocess.run(command, check=True, capture_output=True)  # noqa: S603 - a fixed program


def video(
    folder: Path, *, seconds: float = 3, size: str = "320x180", codec: str = "libx264",
    sound: bool = True, source: str | None = None, extra: tuple[str, ...] = (),
) -> bytes:  # fmt: skip
    """A test card with a tone, and a name and a place in its metadata as a phone would write."""
    target = folder / "made.mp4"
    drawn = source or f"testsrc2=size={size}:rate=24:duration={seconds}"
    tone = ("-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}") if sound else ()
    run("-f", "lavfi", "-i", drawn, *tone, "-c:v", codec, "-pix_fmt", "yuv420p", "-preset",
        "ultrafast", *(("-c:a", "aac") if sound else ()), "-metadata", f"title={HIDDEN}",
        "-metadata", "location=+48.1000+011.5000/", "-movflags", "use_metadata_tags", *extra,
        str(target))  # fmt: skip
    return target.read_bytes()


def turned(folder: Path, data: bytes) -> bytes:
    """The same pictures with a note that they are to be shown turned by 90 degrees."""
    (folder / "flat.mp4").write_bytes(data)
    run("-display_rotation", "90", "-i", str(folder / "flat.mp4"), "-c", "copy",
        str(folder / "turned.mp4"))  # fmt: skip
    return (folder / "turned.mp4").read_bytes()
