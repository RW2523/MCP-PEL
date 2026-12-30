"""The gateway's side of local speech (A1, ADR-0050).

``SpeechEngine`` checks the reviewed model files against ``speech-models.lock.json`` and runs each
piece of work as one confined step (``pel_core.sandbox.speech_step``): no network, no program,
read-only model files, memory, CPU and task caps. There is no speech server: the models are loaded
for the step (about a second) and leave memory with it, so nothing keeps running and nothing can
be reached. It runs on the processor, never the GPU.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pel_core.media import MediaRefused, check_wav
from pel_core.sandbox.speech_step import MODES, RECOGNIZER, SYNTHESIZER, VOICES

REPO = Path(__file__).resolve().parents[3]
LOCK_FILE = REPO / "deploy/model-profiles/speech-models.lock.json"
MODELS_DIR = Path.home() / ".local/share/mcp-pel/models/speech"
WORK_ROOT = Path.home() / ".local/share/mcp-pel/work/speech"
MEMORY_MIB, CPU_SECONDS, TASKS, TIMEOUT = 3072, 600, 32, 180.0
MAX_AUDIO_OUTPUT = 16 * 1024 * 1024
"""One spoken text (2,000 characters are about 6 MB of sound), base64 inside JSON."""
VOICE_NAMES = tuple(sorted(VOICES))
DEFAULT_VOICE = "us_heart"
MAX_TRANSCRIPT_CHARS = 20_000


class SpeechFailed(Exception):
    """A speech step failed or refused its input; the code says why, never the content."""


class SpeechCanceled(Exception):
    pass


@dataclass(frozen=True)
class Transcript:
    text: str
    seconds: float
    truncated: bool


@dataclass(frozen=True)
class Spoken:
    wav: bytes
    seconds: float


class Speech(Protocol):
    def transcribe(self, wav: bytes, should_cancel: Callable[[], bool]) -> Transcript: ...

    def speak(
        self, text: str, voice: str, speed_percent: int, should_cancel: Callable[[], bool]
    ) -> Spoken: ...


def tree_digest(folder: Path) -> tuple[str, int]:
    """One SHA-256 over a folder's file names and contents, and how many files it holds."""
    digest, count = hashlib.sha256(), 0
    for path in sorted(p for p in folder.rglob("*") if p.is_file()):
        name = path.relative_to(folder).as_posix()
        digest.update(f"{name}\0{hashlib.sha256(path.read_bytes()).hexdigest()}\n".encode())
        count += 1
    return digest.hexdigest(), count


def _file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class SpeechEngine:
    def __init__(self, models: Path = MODELS_DIR, lock: Path = LOCK_FILE,
                 work_root: Path = WORK_ROOT) -> None:  # fmt: skip
        self._models = models
        self._work = work_root
        self._pins: dict[str, Any] = json.loads(lock.read_text(encoding="utf-8"))["models"]
        self._verified: dict[Path, tuple[int, int, int]] = {}
        self._lock = threading.Lock()

    def installed(self) -> bool:
        """Every pinned file is present with its size (cheap; contents are checked before use)."""
        for model, pinned in self._pins.items():
            for name, entry in pinned["files"].items():
                path = self._models / model / name
                if not path.is_file() or path.stat().st_size != entry["bytes"]:
                    return False
            if any(not (self._models / model / name).is_dir() for name in pinned["folders"]):
                return False
        return True

    def verified(self, model: str) -> bool:
        """The model's files match their reviewed SHA-256. A verified file is remembered until
        its inode, size or time changes; the small folders are read again each time."""
        pinned = self._pins[model]
        with self._lock:
            for name, entry in pinned["files"].items():
                path = self._models / model / name
                try:
                    info = path.stat()
                    key = (info.st_ino, info.st_size, info.st_mtime_ns)
                    if self._verified.get(path) == key:
                        continue
                    if path.is_symlink() or _file_digest(path) != entry["sha256"]:
                        return False
                except OSError:
                    return False
                self._verified[path] = key
            for name, entry in pinned["folders"].items():
                try:
                    if tree_digest(self._models / model / name) != (
                        entry["sha256"], entry["files"],
                    ):  # fmt: skip
                        return False
                except OSError:
                    return False
        return True

    def _step(
        self, mode: str, model: str, message: dict[str, Any], should_cancel: Callable[[], bool],
        max_output: int,
    ) -> dict[str, Any]:  # fmt: skip
        from pel_core.sandbox.runner import SandboxFailed, run_confined  # late: it needs the jobs
        from pel_core.sandbox.scope import user_scopes_available

        assert mode in MODES  # noqa: S101 - fixed by the two callers below
        if not user_scopes_available():
            raise SpeechFailed("isolation_unavailable")  # never without the caps
        if not self.verified(model):
            raise SpeechFailed("model_files_changed")
        self._work.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            return run_confined(
                ["pel_core.sandbox.speech_step", "--mode", mode, "--models", str(self._models)],
                message, work_root=self._work, memory_mib=MEMORY_MIB, cpu_seconds=CPU_SECONDS,
                max_tasks=TASKS, cgroup=True, timeout_seconds=TIMEOUT, max_output=max_output,
                should_cancel=should_cancel,
            )  # fmt: skip
        except SandboxFailed as failed:
            if str(failed) == "canceled":
                raise SpeechCanceled from None
            raise SpeechFailed(str(failed)) from None

    def transcribe(self, wav: bytes, should_cancel: Callable[[], bool]) -> Transcript:
        found = self._step(
            "transcribe", RECOGNIZER,
            {"wav_b64": base64.b64encode(wav).decode("ascii"), "max_chars": MAX_TRANSCRIPT_CHARS},
            should_cancel, 1024 * 1024,
        )  # fmt: skip
        text = "".join(c for c in str(found["text"]) if c.isprintable())
        return Transcript(text[:MAX_TRANSCRIPT_CHARS], float(found["seconds"]),
                          bool(found["truncated"]))  # fmt: skip

    def speak(
        self, text: str, voice: str, speed_percent: int, should_cancel: Callable[[], bool]
    ) -> Spoken:
        if voice not in VOICES:
            raise SpeechFailed("bad_input")
        made = self._step(
            "speak", SYNTHESIZER,
            {"text": text, "voice": voice, "speed_percent": speed_percent},
            should_cancel, MAX_AUDIO_OUTPUT,
        )  # fmt: skip
        try:
            wav, info = check_wav(base64.b64decode(str(made["wav_b64"]), validate=True))
        except (MediaRefused, ValueError):
            raise SpeechFailed("unusable_audio") from None
        return Spoken(wav, round(info.seconds, 1))
