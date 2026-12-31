"""A1 speech, offline parts (ADR-0050): what counts as a recording, the reviewed model files, the
confined step's walls, and voice sessions that keep nothing and end when they must."""

from __future__ import annotations

import array
import itertools
import json
import math
import os
import struct
import threading
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from tests.unit.test_e4_live_vision import ME, OTHER, Clock, Owners, session_job
from tests.unit.test_f1_document_extract import pytestmark as confined_only
from tests.unit.test_workflow_engine import GRANT

import pel_core.jobs  # noqa: F401 - the runner needs the jobs package first
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.media import MediaRefused, build_wav, check_wav
from pel_core.media.wav import samples_of
from pel_core.sandbox.runner import SandboxFailed, run_confined
from pel_core.sandbox.speech_step import (
    VOICES,
    WINDOW_SECONDS,
    efficient_cores,
    mono,
    windows,
)
from pel_core.speech.engine import (
    LOCK_FILE,
    VOICE_NAMES,
    SpeechCanceled,
    SpeechEngine,
    SpeechFailed,
    Spoken,
    Transcript,
    tree_digest,
)
from pel_core.speech.live import IDLE_SECONDS, LiveVoice, TurnRefused, VoiceSession


def tone(seconds: float = 0.5, rate: int = 16_000, level: int = 8_000) -> bytes:
    n = int(seconds * rate)
    return array.array("h", (int(level * math.sin(i / 8)) for i in range(n))).tobytes()


def riff(*chunks: tuple[bytes, bytes]) -> bytes:
    body = b"".join(k + struct.pack("<I", len(v)) + v + b"\0" * (len(v) & 1) for k, v in chunks)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WAVE" + body


def fmt(form: int = 1, channels: int = 1, rate: int = 16_000, bits: int = 16) -> bytes:
    block = channels * bits // 8
    return struct.pack("<HHIIHH", form, channels, rate, rate * block, block, bits)


# --- recordings ---------------------------------------------------------------------------------


def test_a_recording_is_rebuilt_with_nothing_but_its_sound() -> None:
    sound = tone()
    hidden = riff((b"LIST", b"INFOIART\x05\0\0\0Jane\0\0"), (b"fmt ", fmt()), (b"data", sound),
                  (b"bext", b"recorded at home"))  # fmt: skip
    clean, info = check_wav(hidden)
    assert (info.rate, info.channels, info.seconds, info.dropped_chunks) == (16_000, 1, 0.5, 2)
    assert clean == build_wav(sound, 16_000)
    assert b"Jane" not in clean
    assert b"home" not in clean
    assert samples_of(clean) == sound
    assert check_wav(clean) == (clean, info.__class__(16_000, 1, 8_000, 0))


def test_the_extensible_header_is_read_only_for_plain_samples() -> None:
    plain = b"\x01\x00\x00\x00\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
    tail = struct.pack("<HHI", 22, 16, 3)
    header = fmt(form=0xFFFE, channels=2) + tail
    clean, info = check_wav(riff((b"fmt ", header + plain), (b"data", tone())))
    assert info.channels == 2
    assert clean[20:22] == b"\x01\x00"  # stored as plain PCM
    with pytest.raises(MediaRefused, match="compressed"):
        check_wav(riff((b"fmt ", header + b"\x55" + plain[1:]), (b"data", tone())))


@pytest.mark.parametrize(
    ("data", "why"),
    [
        (b"", "not_wav"),
        (b"ID3\x04 an mp3 file ......", "not_wav"),
        (build_wav(tone(), 16_000)[:-2], "truncated"),
        (build_wav(tone(), 16_000) + b"PK\x03\x04", "trailing_data"),
        (riff((b"fmt ", fmt())), "no_sound"),
        (riff((b"fmt ", fmt()), (b"data", b"")), "no_sound"),
        (riff((b"fmt ", fmt()), (b"data", b"\0\0\0")), "truncated"),
        (riff((b"data", tone()), (b"fmt ", fmt())), "bad_chunk"),
        (riff((b"fmt ", fmt()), (b"data", tone()), (b"data", tone())), "bad_chunk"),
        (riff((b"fmt ", fmt(form=0x55)), (b"data", tone())), "compressed"),  # MP3 inside a WAV
        (riff((b"fmt ", fmt(form=3, bits=32)), (b"data", tone())), "compressed"),
        (riff((b"fmt ", fmt(bits=8)), (b"data", tone())), "bad_header"),
        (riff((b"fmt ", fmt(channels=6)), (b"data", tone())), "bad_header"),
        (riff((b"fmt ", fmt(rate=192_000)), (b"data", tone())), "bad_header"),
        (riff((b"fmt ", fmt(rate=0)), (b"data", tone())), "bad_header"),
        (riff((b"fmt ", fmt()[:10]), (b"data", tone())), "bad_header"),
        (riff(*[(b"junk", b"")] * 1_001), "too_many_chunks"),
    ],
)
def test_anything_else_is_refused(data: bytes, why: str) -> None:
    with pytest.raises(MediaRefused, match=f"^{why}$"):
        check_wav(data)


def test_a_chunk_cannot_claim_more_than_the_file_holds() -> None:
    bad = bytearray(build_wav(tone(), 16_000))
    bad[40:44] = struct.pack("<I", 2**32 - 1)
    with pytest.raises(MediaRefused, match="truncated"):
        check_wav(bytes(bad))


def test_two_channels_become_one_and_long_recordings_are_cut_where_it_is_quiet() -> None:
    stereo = array.array("h", [100, 300, -50, -150]).tobytes()
    assert list(mono(build_wav(stereo, 8_000, 2), 2)) == [200, -100]
    rate = 8_000
    loud = array.array("h", [9_000, -9_000] * (35 * rate))  # 70 seconds
    quiet_at = 26 * rate
    loud[quiet_at : quiet_at + rate] = array.array("h", [0] * rate)
    pieces = windows(loud, rate)
    assert pieces[0][0] == 0
    assert quiet_at <= pieces[0][1] <= quiet_at + rate  # the pause, not the 30-second mark
    assert pieces[-1][1] == len(loud)
    assert all(a[1] == b[0] for a, b in itertools.pairwise(pieces))  # nothing lost
    assert all(end - start <= WINDOW_SECONDS * rate for start, end in pieces)
    assert windows(array.array("h", [1] * 10), rate) == [(0, 10)]


# --- the reviewed files --------------------------------------------------------------------------


def pinned(tmp_path: Path) -> tuple[SpeechEngine, Path]:
    models = tmp_path / "models"
    lock: dict[str, Any] = {"models": {}}
    for name in json.loads(LOCK_FILE.read_text())["models"]:
        folder = models / name / "data"
        folder.mkdir(parents=True)
        (folder / "a").write_bytes(b"1")
        (models / name / "model.onnx").write_bytes(b"weights")
        digest, count = tree_digest(folder)
        sha = __import__("hashlib").sha256(b"weights").hexdigest()
        lock["models"][name] = {
            "files": {"model.onnx": {"bytes": 7, "sha256": sha}},
            "folders": {"data": {"sha256": digest, "files": count}},
        }
    (tmp_path / "lock.json").write_text(json.dumps(lock))
    return SpeechEngine(models, tmp_path / "lock.json", tmp_path / "work"), models


def test_changed_model_files_are_never_used(tmp_path: Path) -> None:
    engine, models = pinned(tmp_path)
    name = "kokoro-multi-lang-v1_0"
    assert engine.installed()
    assert engine.verified(name)
    (models / name / "model.onnx").write_bytes(b"WEIGHTS")  # same size, other content
    assert engine.installed()  # the cheap look cannot tell...
    assert not engine.verified(name)  # ...the check before use does
    with pytest.raises(SpeechFailed, match=r"model_files_changed|isolation_unavailable"):
        engine.speak("hello", "us_heart", 100, lambda: False)
    (models / name / "model.onnx").write_bytes(b"weights")
    assert engine.verified(name)
    (models / name / "data/extra").write_bytes(b"planted")
    assert not engine.verified(name)
    (models / name / "data/extra").unlink()
    (models / name / "model.onnx").unlink()
    assert not engine.installed()
    assert not engine.verified(name)


def test_the_lock_names_each_source_version_and_licence_and_the_voices_match_the_tools() -> None:
    lock = json.loads(LOCK_FILE.read_text())
    assert set(lock["models"]) == {"parakeet-tdt-0.6b-v3-int8", "kokoro-multi-lang-v1_0"}
    for entry in lock["models"].values():
        assert "revision " in entry["source"]
        assert entry["license"]
        assert all(len(f["sha256"]) == 64 for f in entry["files"].values())
    assert "GPL-3.0" in lock["engine"]["license"]
    from pel_core.gateway.speech_tools import Voice

    assert set(VOICE_NAMES) == set(VOICES) == set(Voice.__args__)  # type: ignore[attr-defined]


def test_every_local_model_fits_what_list_models_may_return() -> None:
    """``video`` was missing from the declared kinds, so the tool failed with video switched on."""
    from pel_core.models import MODELS
    from pel_core.registry.self_service import LIST_MODELS

    rows = [{"id": m.id, "application": m.application, "kind": m.kind, "licence": m.licence,
             "support": "device-verified", "tools": list(m.tools)} for m in MODELS]  # fmt: skip
    Draft202012Validator(LIST_MODELS.output_schema).validate({"models": rows})


def test_the_efficient_cores_are_the_slower_ones_and_only_when_they_differ(tmp_path: Path) -> None:
    def machine(name: str, *capacity: str) -> Path:
        for core, size in enumerate(capacity):
            folder = tmp_path / name / f"cpu{core}"
            folder.mkdir(parents=True)
            (folder / "cpu_capacity").write_text(size + "\n")
        return tmp_path / name

    assert efficient_cores(machine("gb10", "718", "731", "997", "1017", "1024")) == {0, 1}
    assert efficient_cores(machine("alike", "1024", "1024")) == set()
    assert efficient_cores(machine("odd", "718", "unknown")) == set()
    assert efficient_cores(tmp_path / "missing") == set()


@confined_only
def test_the_speech_step_can_reach_nothing_but_its_model_folder(tmp_path: Path) -> None:
    models = tmp_path / "models" / "speech"
    models.mkdir(parents=True)
    (tmp_path / "artifacts").mkdir()
    home = tmp_path / "home"
    (home / ".config/mcp-pel").mkdir(parents=True)

    def step(*extra: str, message: dict[str, Any] | None = None) -> dict[str, Any]:
        return run_confined(
            ["pel_core.sandbox.speech_step", "--mode", "transcribe", "--models", str(models),
             *extra], message or {}, work_root=tmp_path, memory_mib=2048, cpu_seconds=30,
            max_tasks=16, cgroup=False, timeout_seconds=30, should_cancel=lambda: False,
        )  # fmt: skip

    probe = step("--probe", "--probe-home", str(home))
    assert probe.pop("read_models") == "allowed"
    allowed = os.sched_getaffinity(0)  # the fast cores overheat the board (2026-12-30)
    cores = {int(core) for core in probe.pop("cores").split(",")}
    assert cores == ((efficient_cores() & allowed) or allowed)
    assert set(probe) == {"run_program", "tcp", "read_operator_folder", "read_artifacts",
                          "write_models"}  # fmt: skip
    assert all(outcome.startswith("blocked") for outcome in probe.values()), probe
    import base64

    def recording(sound: bytes) -> dict[str, Any]:
        return {"wav_b64": base64.b64encode(build_wav(sound, 16_000)).decode(), "max_chars": 100}

    # Silence is answered without loading a model at all (there is none in this folder).
    assert step(message=recording(bytes(32_000))) == {"seconds": 1.0, "text": "",
                                                      "truncated": False}  # fmt: skip
    with pytest.raises(SandboxFailed, match="speech_failed"):  # the library's own words stay in
        step(message=recording(tone()))
    with pytest.raises(SandboxFailed, match="not_wav"):
        step(message={"wav_b64": base64.b64encode(b"ID3 not sound").decode(), "max_chars": 9})


# --- voice sessions ------------------------------------------------------------------------------


class FakeSpeech:
    def __init__(self) -> None:
        self.heard: list[bytes] = []
        self.said: list[tuple[str, str, int]] = []
        self.fail: Exception | None = None

    def transcribe(self, wav: bytes, should_cancel: Any) -> Transcript:
        if self.fail is not None:
            raise self.fail
        self.heard.append(wav)
        return Transcript("average engineering salary", 1.0, False)

    def speak(self, text: str, voice: str, speed: int, should_cancel: Any) -> Spoken:
        self.said.append((text, voice, speed))
        return Spoken(build_wav(tone(), 24_000), 0.3)


def voice_job(**request: Any) -> Any:
    job = session_job()
    object.__setattr__(job, "capability", "voice_session")
    object.__setattr__(job, "request", {"minutes": 1, "voice": "gb_emma", **request})
    return job


def running(speech: Any, live: LiveVoice, **parts: Any) -> tuple[threading.Thread, list[Any], Any]:
    """A session job in a thread, as the worker runs it."""
    job, stop = voice_job(), threading.Event()
    outcome: list[Any] = []
    session = VoiceSession(speech, parts.pop("owners", Owners()), live, **parts)

    def work() -> None:
        try:
            outcome.append(session(job, stop.is_set, GRANT))
        except (Canceled, HandlerFailed) as ended:
            outcome.append(ended)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    for _ in range(200):
        if live.sessions(ME):
            break
        threading.Event().wait(0.01)
    return thread, outcome, (job, stop)


def test_a_turn_is_answered_once_and_kept_nowhere() -> None:
    speech, live = FakeSpeech(), LiveVoice()
    thread, outcome, (job, stop) = running(speech, live)
    wav = build_wav(tone(), 16_000)
    assert live.listen(job.id, ME, wav).text == "average engineering salary"
    assert speech.heard == [wav]
    assert live.speak(job.id, ME, "It was approved.", 110).seconds == 0.3
    assert speech.said == [("It was approved.", "gb_emma", 110)]
    (shown,) = live.sessions(ME)
    assert shown["turns"] == 2
    assert live._sessions[job.id].turn is None  # no sound, no words, no answer
    # Someone else's session looks like none.
    assert live.sessions(OTHER) == []
    for call in (
        lambda: live.listen(job.id, OTHER, wav),
        lambda: live.speak("job-x", ME, "a", 100),
    ):
        with pytest.raises(TurnRefused, match="not_found"):
            call()
    stop.set()
    thread.join(5)
    assert isinstance(outcome[0], Canceled)
    assert live.sessions(ME) == []


def test_a_bad_recording_does_not_end_the_session_but_a_stop_does() -> None:
    speech, live = FakeSpeech(), LiveVoice()
    thread, outcome, (job, _) = running(speech, live)
    speech.fail = SpeechFailed("speech_failed")
    with pytest.raises(TurnRefused, match="speech_failed"):
        live.listen(job.id, ME, b"x")
    speech.fail = None
    assert live.listen(job.id, ME, b"x").text
    speech.fail = SpeechCanceled()
    with pytest.raises(TurnRefused, match="ended"):
        live.listen(job.id, ME, b"x")
    thread.join(5)
    assert isinstance(outcome[0], Canceled)


def test_only_one_turn_waits_at_a_time_and_a_closing_session_answers_it() -> None:
    live = LiveVoice()
    live.open("s1", ME, "us_heart", 60)
    refused: list[str] = []

    def first() -> None:
        try:
            live.listen("s1", ME, b"sound")
        except TurnRefused as why:
            refused.append(str(why))

    waiting = threading.Thread(target=first, daemon=True)
    waiting.start()
    while live.waiting("s1") is None:
        threading.Event().wait(0.01)
    with pytest.raises(TurnRefused, match="busy"):
        live.speak("s1", ME, "hello", 100)
    live.close("s1")  # stopped, out of time or revoked: the page is told at once
    waiting.join(5)
    assert refused == ["ended"]


def test_the_owner_is_checked_before_every_turn_and_while_it_waits() -> None:
    speech, live = FakeSpeech(), LiveVoice()
    owners = Owners()
    thread, outcome, (job, _) = running(speech, live, owners=owners)
    owners.fail_after = 0  # the grant is withdrawn
    with pytest.raises(TurnRefused, match="ended"):
        live.listen(job.id, ME, b"said after the grant was withdrawn")
    thread.join(5)
    assert str(outcome[0]) == "not_authorized"
    assert speech.heard == []  # never given to the model


@pytest.mark.parametrize(("step", "ended"), [(30.0, "time_limit"), (0.0, "idle")])
def test_a_session_ends_at_its_lifetime_or_when_nobody_speaks(step: float, ended: str) -> None:
    clock, live = Clock(), LiveVoice()

    def sleep(_: float) -> None:
        clock.now += step or 1.0

    job = voice_job(minutes=1 if step else 10)
    result = VoiceSession(FakeSpeech(), Owners(), live, monotonic=clock, sleep=sleep)(
        job, lambda: False, GRANT
    )
    assert result == {"turns": 0, "ended": ended}
    assert clock.now >= (60 if step else IDLE_SECONDS)
    assert live.sessions(ME) == []


@pytest.mark.parametrize("minutes", [0, 11, "5", None])
def test_a_session_never_runs_longer_than_ten_minutes(minutes: Any) -> None:
    with pytest.raises(HandlerFailed, match="bad_inputs"):
        VoiceSession(FakeSpeech(), Owners(), LiveVoice())(
            voice_job(minutes=minutes), lambda: False, GRANT
        )
