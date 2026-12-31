"""Speech inside a confined step (A1, ADR-0050): ``python -I -m pel_core.sandbox.speech_step``.

Started by ``run_confined`` with an empty environment and a fresh work folder. It confines itself
(Landlock, seccomp, rlimits; no network at all, no program may run) before it reads its input and
before it loads the speech library, so the native code that parses sound and text never runs
outside the sandbox. The reviewed model folder is read-only.

- **transcribe**: 16-bit PCM WAV in, text out (Parakeet TDT 0.6B v3). Long recordings are cut at
  the quietest moment before 30 seconds. A recording without any sound is not shown to the model.
- **speak**: text in, 16-bit mono WAV out (Kokoro 82M), with one of four reviewed stock voices.
  There is no voice cloning: no input of this step can carry a voice.

It never sees a person, a grant, a file name or a database.
"""

from __future__ import annotations

import argparse
import array
import base64
import json
import os
import sys
from pathlib import Path
from typing import Any

import pel_core
from pel_core.media.png import MediaRefused
from pel_core.media.wav import build_wav, check_wav, samples_of
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.parent import die_with_parent

MAX_INPUT_BYTES = 24 * 1024 * 1024
MODES = ("transcribe", "speak")
RECOGNIZER, SYNTHESIZER = "parakeet-tdt-0.6b-v3-int8", "kokoro-multi-lang-v1_0"
VOICES = {"us_heart": (3, "us"), "us_michael": (16, "us"),
          "gb_emma": (21, "gb"), "gb_george": (26, "gb")}  # fmt: skip
"""Voice name → Kokoro's speaker number and the pronunciation list to use."""
TRANSCRIBE_THREADS, SPEAK_THREADS = 4, 8
"""On the efficient cores. Each thread reserves address space: eight are too many for a long
recording under the step's memory cap."""
CPU_FOLDER = Path("/sys/devices/system/cpu")
EFFICIENT_SHARE = 0.8
"""A core with less than this share of the fastest core's capacity is an efficient one."""
MAX_SECONDS = 600
WINDOW_SECONDS, SEARCH_SECONDS, QUIET_SECONDS = 30, 8, 0.2
SILENT_PEAK = 200
"""Below this peak (of 32,767) a recording has no speech in it: about -44 dB."""
MAX_SPEAK_CHARS = 2_000


class Refused(Exception):
    """The input cannot be used; the code says why (never its content)."""


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document))
    sys.stdout.flush()
    return 0


def efficient_cores(folder: Path = CPU_FOLDER) -> set[int]:
    """The processor's slower, cooler cores; empty when all are alike or it does not say."""
    try:
        capacity = {int(f.parent.name[3:]): int(f.read_text())
                    for f in folder.glob("cpu[0-9]*/cpu_capacity")}  # fmt: skip
    except (OSError, ValueError):
        return set()
    fastest = max(capacity.values(), default=0)
    return {core for core, size in capacity.items() if size < EFFICIENT_SHARE * fastest}


def stay_cool() -> None:
    """Keep this process, and every thread it starts, on the efficient cores. The fast cores took
    the board to 84 °C while speaking; these stay near 54 °C (measured 2026-12-30)."""
    cores = efficient_cores() & os.sched_getaffinity(0)
    if cores:
        os.sched_setaffinity(0, cores)


def mono(clean: bytes, channels: int) -> array.array[int]:
    samples = array.array("h")
    samples.frombytes(samples_of(clean))
    if channels == 1:
        return samples
    return array.array("h", ((a + b) // 2 for a, b in zip(samples[::2], samples[1::2],
                                                         strict=True)))  # fmt: skip


def windows(samples: array.array[int], rate: int) -> list[tuple[int, int]]:
    """Cut a long recording into pieces of at most ``WINDOW_SECONDS``, each at the quietest
    moment of its last seconds, so that a word is rarely cut in two."""
    longest, block = WINDOW_SECONDS * rate, max(1, int(QUIET_SECONDS * rate))
    pieces, start = [], 0
    while len(samples) - start > longest:
        first = start + longest - SEARCH_SECONDS * rate
        cuts = range(first, start + longest - block, block)
        quietest = min(cuts, key=lambda at: sum(abs(v) for v in samples[at : at + block : 8]))
        pieces.append((start, quietest + block // 2))
        start = pieces[-1][1]
    pieces.append((start, len(samples)))
    return pieces


def transcribe(message: dict[str, Any], models: Path) -> dict[str, Any]:
    try:
        clean, info = check_wav(base64.b64decode(message["wav_b64"], validate=True))
    except MediaRefused as refused:
        raise Refused(str(refused)) from None
    if info.seconds > MAX_SECONDS:
        raise Refused("too_long")
    max_chars = int(message["max_chars"])
    samples = mono(clean, info.channels)
    found = {"seconds": round(info.seconds, 1), "text": "", "truncated": False}
    if max(max(samples), -min(samples)) < SILENT_PEAK:
        return found
    import sherpa_onnx

    folder = models / RECOGNIZER
    recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
        str(folder / "encoder.int8.onnx"), str(folder / "decoder.int8.onnx"),
        str(folder / "joiner.int8.onnx"), str(folder / "tokens.txt"),
        num_threads=TRANSCRIBE_THREADS, model_type="nemo_transducer",
    )  # fmt: skip
    parts = []
    for start, end in windows(samples, info.rate):
        stream = recognizer.create_stream()
        stream.accept_waveform(info.rate, [v / 32768 for v in samples[start:end]])
        recognizer.decode_stream(stream)
        parts.append(stream.result.text.strip())
    text = " ".join(p for p in parts if p)
    return {**found, "text": text[:max_chars], "truncated": len(text) > max_chars}


def speak(message: dict[str, Any], models: Path) -> dict[str, Any]:
    text = " ".join("".join(c if c.isprintable() else " " for c in message["text"]).split())
    speaker, accent = VOICES[message["voice"]]
    speed = int(message["speed_percent"]) / 100
    if not text or len(text) > MAX_SPEAK_CHARS or not 0.5 <= speed <= 2:
        raise Refused("bad_input")
    import sherpa_onnx

    folder = models / SYNTHESIZER
    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                model=str(folder / "model.onnx"), voices=str(folder / "voices.bin"),
                tokens=str(folder / "tokens.txt"), data_dir=str(folder / "espeak-ng-data"),
                lexicon=str(folder / f"lexicon-{accent}-en.txt"),
            ),
            num_threads=SPEAK_THREADS,
        ),
        max_num_sentences=1,
    )  # fmt: skip
    if not config.validate():
        raise Refused("model_files")
    made = sherpa_onnx.OfflineTts(config).generate(text, sid=speaker, speed=speed)
    if not made.samples:
        raise Refused("nothing_to_say")
    pcm = array.array("h", (max(-32767, min(32767, int(v * 32767))) for v in made.samples))
    rate = int(made.sample_rate)
    wav = build_wav(pcm.tobytes(), rate)
    return {"wav_b64": base64.b64encode(wav).decode("ascii"), "seconds": round(len(pcm) / rate, 1)}


def _probe(home: str, models: Path) -> dict[str, str]:
    """Test-only (``--probe``): what this confined process may do."""
    import socket
    import subprocess

    outcome: dict[str, str] = {}

    def attempt(name: str, action: Any) -> None:
        try:
            action()
            outcome[name] = "allowed"
        except (OSError, subprocess.SubprocessError) as error:
            outcome[name] = f"blocked:{type(error).__name__}"

    attempt("run_program", lambda: subprocess.run(["/usr/bin/id"], check=True, env={}))
    attempt("tcp", lambda: socket.create_connection(("127.0.0.1", 5432), timeout=1))
    attempt("read_operator_folder", lambda: list((Path(home) / ".config/mcp-pel").iterdir()))
    attempt("read_artifacts", lambda: list((models.parents[1] / "artifacts").iterdir()))
    attempt("write_models", lambda: (models / "planted").write_bytes(b"x"))
    attempt("read_models", lambda: list(models.iterdir()))
    outcome["cores"] = ",".join(str(core) for core in sorted(os.sched_getaffinity(0)))
    return outcome


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel-speech-step")
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--probe-home", default="/nonexistent")
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):
        return _emit({"ok": False, "error": "parent_gone"})
    stay_cool()  # before the sandbox hides /sys, and before any thread exists
    workdir, models = args.workdir.resolve(), args.models.resolve()
    runtime = [
        Path(sys.base_prefix), Path(sys.prefix), Path(pel_core.__file__).resolve().parents[2],
        Path("/usr"), Path("/lib"), Path("/etc/ld.so.cache"), Path("/dev/urandom"), models,
    ]  # fmt: skip
    try:
        confine(
            read_only=runtime, read_write=[workdir, Path("/dev/null")],
            memory_mib=args.memory_mib, cpu_seconds=args.cpu_seconds, max_tasks=args.max_tasks,
        )  # fmt: skip
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})
    if args.probe:
        return _emit({"ok": True, "result": _probe(args.probe_home, models)})
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    if len(raw) > MAX_INPUT_BYTES:
        return _emit({"ok": False, "error": "bad_input"})
    try:
        message = json.loads(raw)
        run = transcribe if args.mode == "transcribe" else speak
        return _emit({"ok": True, "result": run(message, models)})
    except Refused as refused:
        return _emit({"ok": False, "error": str(refused)})
    except MemoryError:
        return _emit({"ok": False, "error": "memory_limit"})
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    except Exception:
        return _emit({"ok": False, "error": "speech_failed"})  # the library's text stays here


if __name__ == "__main__":
    sys.exit(main())
