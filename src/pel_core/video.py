"""The gateway's side of recorded video (ADR-0051).

Every look into a video is one confined step (``pel_core.sandbox.video_step``: no network, only
ffmpeg and ffprobe may run, memory, CPU and task caps, on the processor's efficient cores). The
gateway itself never decodes a picture or a sound; it checks what the step hands back.
"""

from __future__ import annotations

import base64
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pel_core.media import MediaRefused, check_mp4, check_wav, sanitize_png
from pel_core.sandbox.video_step import FFMPEG, FFPROBE, MODES

WORK_ROOT = Path.home() / ".local/share/mcp-pel/work/video"
MEMORY_MIB, CPU_SECONDS, TASKS, TIMEOUT = 3072, 900, 64, 300.0
MAX_OUTPUT = 24 * 1024 * 1024
"""A 16 MiB file, base64 inside JSON; eight small pictures are less."""
CLEAN_TIMEOUT = 60.0
"""Storing a video waits for this step, and it only copies."""
CLEANING = 2
"""Videos rebuilt at the same time while they are stored."""


class VideoFailed(Exception):
    """A video step failed or refused its input; the code says why, never the content."""


class VideoCanceled(Exception):
    pass


@dataclass(frozen=True)
class About:
    seconds: float
    width: int
    height: int
    has_sound: bool


@dataclass(frozen=True)
class Frame:
    at_seconds: float
    png: bytes


@dataclass(frozen=True)
class Sound:
    wav: bytes
    seconds: float
    truncated: bool


Stop = Callable[[], bool]


class Video(Protocol):
    def clean(self, mp4: bytes) -> tuple[bytes, About]: ...

    def frames(self, mp4: bytes, count: int, should_cancel: Stop) -> tuple[list[Frame], About]: ...

    def picture(self, mp4: bytes, at_seconds: float, should_cancel: Stop) -> bytes: ...

    def sound(self, mp4: bytes, start: float, end: float | None, should_cancel: Stop) -> Sound: ...

    def cut(
        self, mp4: bytes, start: float, end: float | None, keep_sound: bool,
        max_height: int | None, should_cancel: Stop,
    ) -> tuple[bytes, About]: ...  # fmt: skip


def _never() -> bool:
    return False


def _about(found: dict[str, Any]) -> About:
    about = found["about"]
    return About(float(about["seconds"]), int(about["width"]), int(about["height"]),
                 bool(about["has_sound"]))  # fmt: skip


def _bytes(text: Any) -> bytes:
    return base64.b64decode(str(text), validate=True)


class VideoReader:
    def __init__(self, work_root: Path = WORK_ROOT) -> None:
        self._work = work_root
        self._cleaning = threading.Semaphore(CLEANING)  # uploads are not jobs: no queue holds them

    @staticmethod
    def installed() -> bool:
        return FFMPEG.is_file() and FFPROBE.is_file()

    def _step(
        self, mode: str, mp4: bytes, should_cancel: Stop, timeout: float = TIMEOUT, **message: Any
    ) -> dict[str, Any]:
        from pel_core.sandbox.runner import SandboxFailed, run_confined  # late: it needs the jobs
        from pel_core.sandbox.scope import user_scopes_available

        assert mode in MODES  # noqa: S101 - fixed by the callers below
        if not user_scopes_available():
            raise VideoFailed("isolation_unavailable")  # never without the caps
        self._work.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            return run_confined(
                ["pel_core.sandbox.video_step", "--mode", mode],
                {"mp4_b64": base64.b64encode(mp4).decode("ascii"), **message},
                work_root=self._work, memory_mib=MEMORY_MIB, cpu_seconds=CPU_SECONDS,
                max_tasks=TASKS, cgroup=True, timeout_seconds=timeout, max_output=MAX_OUTPUT,
                should_cancel=should_cancel,
            )  # fmt: skip
        except SandboxFailed as failed:
            if str(failed) == "canceled":
                raise VideoCanceled from None
            raise VideoFailed(str(failed)) from None

    def _mp4(self, found: dict[str, Any]) -> bytes:
        try:
            made = _bytes(found["mp4_b64"])
            check_mp4(made)
        except (MediaRefused, ValueError, KeyError):
            raise VideoFailed("unusable_video") from None
        return made

    def clean(self, mp4: bytes) -> tuple[bytes, About]:
        with self._cleaning:
            found = self._step("clean", mp4, _never, CLEAN_TIMEOUT)
        return self._mp4(found), _about(found)

    def frames(self, mp4: bytes, count: int, should_cancel: Stop) -> tuple[list[Frame], About]:
        found = self._step("frames", mp4, should_cancel, count=count)
        try:
            shown = [Frame(float(f["at_seconds"]), sanitize_png(_bytes(f["png_b64"]))[0])
                     for f in found["frames"]]  # fmt: skip
        except (MediaRefused, ValueError, KeyError, TypeError):
            raise VideoFailed("unusable_picture") from None
        return shown, _about(found)

    def picture(self, mp4: bytes, at_seconds: float, should_cancel: Stop) -> bytes:
        found = self._step("picture", mp4, should_cancel, start_seconds=at_seconds)
        try:
            return sanitize_png(_bytes(found["png_b64"]))[0]
        except (MediaRefused, ValueError, KeyError):
            raise VideoFailed("unusable_picture") from None

    def sound(self, mp4: bytes, start: float, end: float | None, should_cancel: Stop) -> Sound:
        found = self._step("sound", mp4, should_cancel, start_seconds=start, end_seconds=end)
        try:
            wav, info = check_wav(_bytes(found["wav_b64"]))
        except (MediaRefused, ValueError, KeyError):
            raise VideoFailed("unusable_sound") from None
        return Sound(wav, round(info.seconds, 1), bool(found["truncated"]))

    def cut(
        self, mp4: bytes, start: float, end: float | None, keep_sound: bool,
        max_height: int | None, should_cancel: Stop,
    ) -> tuple[bytes, About]:  # fmt: skip
        found = self._step("cut", mp4, should_cancel, start_seconds=start, end_seconds=end,
                           keep_sound=keep_sound, max_height=max_height)  # fmt: skip
        return self._mp4(found), _about(found)
