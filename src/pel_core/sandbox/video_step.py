"""Recorded video inside a confined step (ADR-0051): ``python -I -m pel_core.sandbox.video_step``.

Started by ``run_confined`` with an empty environment and a fresh work folder. It confines itself
(Landlock, seccomp, rlimits; no network at all) before it reads the video from stdin. The only
programs it may run are ``/usr/bin/ffprobe`` and ``/usr/bin/ffmpeg`` (the DGX OS package), which
inherit the same walls; they read one MP4 from the work folder and may open nothing but files.

- **clean**: the first picture track and the first AAC sound track, copied into a new MP4. Place,
  device, names, timed data tracks and data hidden between the pictures are left out.
- **frames**: some pictures spread over the video, drawn as small PNGs for the vision model.
- **picture**, **sound**, **cut**: one PNG, a 16 kHz mono WAV, or a shorter MP4.

It never sees a person, a grant, a file name or a database.
"""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pel_core
from pel_core.media.wav import build_wav
from pel_core.sandbox.confine import ConfinementError, confine
from pel_core.sandbox.document_extract import LOADER
from pel_core.sandbox.parent import die_with_parent
from pel_core.sandbox.speech_step import stay_cool

FFMPEG, FFPROBE = Path("/usr/bin/ffmpeg"), Path("/usr/bin/ffprobe")
MODES = ("clean", "frames", "picture", "sound", "cut")
MAX_INPUT_BYTES = 16 * 1024 * 1024
MAX_SECONDS = 600
MAX_PIXELS = 4096 * 2304
CODECS = {"h264": "filter_units=remove_types=6", "hevc": "filter_units=remove_types=39|40"}
"""Accepted picture codecs, and the filter that drops their free-form messages (SEI)."""
SOUND_CODEC = "aac"
FRAME_PIXELS = 768
"""The longer side of a picture shown to the model."""
MAX_FRAMES = 8
MAX_SOUND_SECONDS = 480
MAX_CUT_SECONDS = 120
CUT_BYTES = 13_000_000
"""What a cut may weigh: the bit rate is chosen to stay below it (an artifact holds 16 MiB)."""
CUT_BITRATE = 6_000_000
SOUND_BITRATE = 128_000
HEIGHTS = (480, 720, 1080)
SOUND_RATE = 16_000
THREADS = "4"
PROGRAM_SECONDS = 240


class Refused(Exception):
    """The video cannot be used; the code says why (never its content)."""


def _emit(document: dict[str, Any]) -> int:
    sys.stdout.write(json.dumps(document))
    sys.stdout.flush()
    return 0


def _run(program: Path, *arguments: str, folder: Path) -> bytes:
    try:
        done = subprocess.run(  # noqa: S603 - a fixed program, our own work folder
            [str(program), "-hide_banner", "-loglevel", "error", *arguments],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=PROGRAM_SECONDS, check=False,
            env={}, cwd=folder,
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise Refused("video_timeout") from None
    except OSError:
        raise Refused("video_reader_unavailable") from None
    if done.returncode != 0:
        raise Refused("unreadable_video")
    return done.stdout


def _input(source: Path) -> list[str]:
    """Only this file, only as MP4, and nothing it points to."""
    return ["-protocol_whitelist", "file", "-f", "mov", "-max_pixels", str(MAX_PIXELS),
            "-threads", THREADS, "-i", str(source)]  # fmt: skip


def facts(source: Path) -> dict[str, Any]:
    """What the file holds, or a refusal. ``width`` and ``height`` are as shown (turned)."""
    raw = _run(FFPROBE, "-protocol_whitelist", "file", "-f", "mov", "-show_format",
               "-show_streams", "-of", "json", str(source), folder=source.parent)  # fmt: skip
    try:
        found = json.loads(raw)
        streams = found["streams"]
        seconds = float(found["format"]["duration"])
        pictures = [s for s in streams if s.get("codec_type") == "video"]
        sounds = [s for s in streams if s.get("codec_type") == "audio"]
        if not pictures:
            raise Refused("no_pictures")
        first = pictures[0]
        width, height = int(first["width"]), int(first["height"])
        turns = [int(d["rotation"]) for d in first.get("side_data_list", []) if "rotation" in d]
    except (KeyError, ValueError, TypeError):
        raise Refused("unreadable_video") from None
    if str(first.get("codec_name")) not in CODECS:
        raise Refused("unsupported_video")
    if not 0 < seconds <= MAX_SECONDS:
        raise Refused("too_long")
    if width < 16 or height < 16 or width * height > MAX_PIXELS:
        raise Refused("too_large")
    if turns and turns[0] % 180:
        width, height = height, width
    heard = bool(sounds) and str(sounds[0].get("codec_name")) == SOUND_CODEC
    return {"seconds": round(seconds, 2), "width": width, "height": height, "has_sound": heard,
            "codec": str(first["codec_name"])}  # fmt: skip


BARE = ["-map_metadata", "-1", "-map_metadata:s", "-1", "-map_chapters", "-1",
        "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact",
        "-write_tmcd", "0", "-movflags", "+faststart", "-f", "mp4"]  # fmt: skip


def clean(source: Path, about: dict[str, Any]) -> bytes:
    target = source.with_name("out.mp4")
    sound = ["-map", "0:a:0"] if about["has_sound"] else []
    tag = ["-tag:v", "hvc1"] if about["codec"] == "hevc" else []  # what Safari plays
    _run(FFMPEG, "-y", *_input(source), "-map", "0:v:0", *sound, "-c", "copy",
         "-bsf:v", CODECS[about["codec"]], *tag, *BARE, str(target),
         folder=source.parent)  # fmt: skip
    return target.read_bytes()


def _picture(source: Path, at: float, side: int) -> bytes:
    """One upright picture; a moment past the last picture gives the last one near it."""
    shrink = (f"scale=w='min({side},iw)':h='min({side},ih)'"
              ":force_original_aspect_ratio=decrease")  # fmt: skip
    for moment in (at, max(0.0, at - 1.0), 0.0):
        png = _run(FFMPEG, "-ss", f"{moment:.3f}", *_input(source), "-map", "0:v:0",
                   "-frames:v", "1", "-vf", shrink, "-pix_fmt", "rgb24", "-map_metadata", "-1",
                   "-c:v", "png", "-f", "image2pipe", "pipe:1", folder=source.parent)  # fmt: skip
        if png:
            return png
    raise Refused("no_pictures")


def frames(source: Path, about: dict[str, Any], count: int) -> list[dict[str, Any]]:
    """``count`` pictures from the middle of equal parts of the video."""
    part = about["seconds"] / count
    moments = [round((n + 0.5) * part, 1) for n in range(count)]
    return [{"at_seconds": at, "png_b64": _text(_picture(source, at, FRAME_PIXELS))}
            for at in moments]  # fmt: skip


def sound(source: Path, about: dict[str, Any], start: float, end: float) -> dict[str, Any]:
    if not about["has_sound"]:
        raise Refused("no_sound")
    stop = min(end, start + MAX_SOUND_SECONDS)
    pcm = _run(FFMPEG, "-ss", f"{start:.3f}", "-t", f"{stop - start:.3f}", *_input(source), "-vn",
               "-map", "0:a:0", "-ac", "1", "-ar", str(SOUND_RATE), "-c:a", "pcm_s16le",
               "-f", "s16le", "pipe:1", folder=source.parent)  # fmt: skip
    if len(pcm) < 2:
        raise Refused("no_sound")
    return {"wav_b64": _text(build_wav(pcm[: len(pcm) // 2 * 2], SOUND_RATE)),
            "seconds": round(len(pcm) / 2 / SOUND_RATE, 1), "truncated": stop < end}  # fmt: skip


def cut(
    source: Path, about: dict[str, Any], start: float, end: float, keep_sound: bool,
    max_height: int | None,
) -> bytes:  # fmt: skip
    if end - start > MAX_CUT_SECONDS:
        raise Refused("cut_too_long")
    target = source.with_name("out.mp4")
    rate = int(min(CUT_BITRATE, CUT_BYTES * 8 / (end - start) - SOUND_BITRATE))
    height = min(max_height or HEIGHTS[-1], about["height"])
    audio = (["-map", "0:a:0", "-c:a", SOUND_CODEC, "-b:a", str(SOUND_BITRATE)]
             if keep_sound and about["has_sound"] else ["-an"])  # fmt: skip
    _run(FFMPEG, "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", *_input(source),
         "-map", "0:v:0", *audio, "-vf", f"scale=-2:{height // 2 * 2}", "-c:v", "libx264",
         "-preset", "veryfast", "-crf", "23", "-maxrate", str(rate), "-bufsize", str(rate * 2),
         "-pix_fmt", "yuv420p", "-threads", THREADS, *BARE, str(target),
         folder=source.parent)  # fmt: skip
    return target.read_bytes()


def _text(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _span(message: dict[str, Any], seconds: float) -> tuple[float, float]:
    start = float(message.get("start_seconds") or 0)
    end = min(float(message.get("end_seconds") or seconds), seconds)
    if not 0 <= start < seconds or end - start < 0.1:
        raise Refused("bad_times")
    return start, end


def work(mode: str, message: dict[str, Any], workdir: Path) -> dict[str, Any]:
    data = base64.b64decode(message["mp4_b64"], validate=True)
    if not 0 < len(data) <= MAX_INPUT_BYTES:
        raise Refused("too_large")
    source = workdir / "in.mp4"
    source.write_bytes(data)
    about = facts(source)
    made: dict[str, Any] = {}
    if mode == "clean":
        made["mp4_b64"] = _text(clean(source, about))
    elif mode == "frames":
        count = int(message["count"])
        if not 1 <= count <= MAX_FRAMES:
            raise Refused("bad_input")
        made["frames"] = frames(source, about, count)
    elif mode == "picture":
        at, _ = _span({"start_seconds": message.get("start_seconds")}, about["seconds"] + 0.2)
        made["png_b64"] = _text(_picture(source, at, max(about["width"], about["height"])))
    elif mode == "sound":
        made = sound(source, about, *_span(message, about["seconds"]))
    else:
        height = message.get("max_height")
        if height is not None and height not in HEIGHTS:
            raise Refused("bad_input")
        start, end = _span(message, about["seconds"])
        made["mp4_b64"] = _text(
            cut(source, about, start, end, message.get("keep_sound") is not False, height)
        )
    return {"about": about, **made}


def _probe(home: str) -> dict[str, str]:
    """Test-only (``--probe``): what this confined process may do."""
    import socket

    outcome: dict[str, str] = {}

    def attempt(name: str, action: Any) -> None:
        try:
            action()
            outcome[name] = "allowed"
        except (OSError, subprocess.SubprocessError) as error:
            outcome[name] = f"blocked:{type(error).__name__}"

    def run(program: str, *extra: str) -> None:
        subprocess.run([program, *extra], check=True, capture_output=True, timeout=10, env={})  # noqa: S603

    attempt("run_ffmpeg", lambda: run(str(FFMPEG), "-version"))
    attempt("run_ffprobe", lambda: run(str(FFPROBE), "-version"))
    attempt("run_other_program", lambda: run("/usr/bin/id"))
    attempt("run_shell", lambda: run("/bin/sh", "-c", "true"))
    attempt("ffmpeg_network", lambda: run(str(FFMPEG), "-i", "http://127.0.0.1:8765/", "-f",
                                          "null", "-"))  # fmt: skip
    attempt("ffmpeg_other_file", lambda: run(str(FFMPEG), "-f", "rawvideo", "-s", "2x2", "-i",
                                             "/etc/passwd", "-f", "null", "-"))  # fmt: skip
    attempt("tcp", lambda: socket.create_connection(("127.0.0.1", 5432), timeout=1))
    attempt("read_operator_folder", lambda: list((Path(home) / ".config/mcp-pel").iterdir()))
    attempt("read_passwd", lambda: Path("/etc/passwd").read_bytes())
    return outcome


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel-video-step")
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--mode", choices=MODES, required=True)
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--memory-mib", type=int, required=True)
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--max-tasks", type=int, default=None)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--probe-home", default="/nonexistent")
    args = parser.parse_args(argv)
    if not die_with_parent(args.parent_pid):
        return _emit({"ok": False, "error": "parent_gone"})
    stay_cool()  # the efficient cores (ADR-0050); before the sandbox hides /sys
    workdir = args.workdir.resolve()
    runtime = [
        Path(sys.base_prefix), Path(sys.prefix), Path(pel_core.__file__).resolve().parents[2],
        Path("/usr"), Path("/lib"), Path("/etc/ld.so.cache"), Path("/dev/urandom"),
    ]  # fmt: skip
    try:
        confine(
            read_only=runtime, read_write=[workdir, Path("/dev/null")],
            memory_mib=args.memory_mib, cpu_seconds=args.cpu_seconds, max_tasks=args.max_tasks,
            executables=[FFMPEG, FFPROBE, LOADER],
        )  # fmt: skip
    except (ConfinementError, OSError, ValueError):
        return _emit({"ok": False, "error": "confinement_failed"})
    if args.probe:
        return _emit({"ok": True, "result": _probe(args.probe_home)})
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES * 3 // 2)
    try:
        return _emit({"ok": True, "result": work(args.mode, json.loads(raw), workdir)})
    except Refused as refused:
        return _emit({"ok": False, "error": str(refused)})
    except MemoryError:
        return _emit({"ok": False, "error": "memory_limit"})
    except (ValueError, KeyError, TypeError):
        return _emit({"ok": False, "error": "bad_input"})
    except OSError:
        return _emit({"ok": False, "error": "unreadable_video"})


if __name__ == "__main__":
    sys.exit(main())
