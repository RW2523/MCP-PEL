"""Recorded video, offline (ADR-0051): the confined step on the real kernel, and the two jobs with
stand-ins for the model, the speech and the reader."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.pngtools import solid
from tests.unit.test_a1_speech import FakeSpeech
from tests.unit.test_e4_live_vision import Owners, session_job
from tests.unit.test_f1_document_extract import pytestmark as confined_only
from tests.unit.test_workflow_engine import GRANT
from tests.videotools import HIDDEN, INSTALLED, turned, video

import pel_core.jobs  # noqa: F401 - the runner needs the jobs package first
from pel_core.artifacts import ArtifactRecord
from pel_core.jobs.recorded_video import SYSTEM, AnalyzeVideo, ProcessVideo
from pel_core.jobs.worker import HandlerFailed
from pel_core.media import build_wav, check_mp4, check_wav, sanitize_png
from pel_core.registry.recorded_video import RECORDED_VIDEO_CAPABILITIES
from pel_core.sandbox.runner import run_confined
from pel_core.sandbox.scope import user_scopes_available
from pel_core.schemas import SideEffectClass
from pel_core.speech.engine import SpeechFailed
from pel_core.video import About, Frame, Sound, VideoFailed, VideoReader

needs_ffmpeg = pytest.mark.skipif(
    not INSTALLED or not user_scopes_available(), reason="needs ffmpeg and systemd user scopes"
)


def never() -> bool:
    return False


# --- the confined step ---------------------------------------------------------------------------


@confined_only
@needs_ffmpeg
def test_a_stored_video_is_rebuilt_without_its_name_and_place(tmp_path: Path) -> None:
    reader = VideoReader(tmp_path / "work")
    raw = video(tmp_path)
    assert HIDDEN.encode() in raw
    assert b"+48.1000" in raw
    clean, about = reader.clean(raw)
    assert HIDDEN.encode() not in clean
    assert b"48.1" not in clean
    check_mp4(clean)
    assert (about.width, about.height, about.has_sound) == (320, 180, True)
    assert 2.9 < about.seconds < 3.2
    # A phone held upright: the turn is kept, and the size is the one a person sees.
    _, upright = reader.clean(turned(tmp_path, raw))
    assert (upright.width, upright.height) == (180, 320)


@confined_only
@needs_ffmpeg
def test_hidden_messages_between_the_pictures_are_dropped(tmp_path: Path) -> None:
    raw = video(tmp_path)
    assert b"x264 - core" in raw  # the encoder's own message; a dashcam writes places here
    assert b"x264 - core" not in VideoReader(tmp_path / "work").clean(raw)[0]


@confined_only
@needs_ffmpeg
@pytest.mark.parametrize(
    ("make", "why"),
    [
        (lambda d: b"not a video at all, only some text" * 9, "unreadable_video"),
        (lambda d: video(d)[:4000], "unreadable_video"),
        (lambda d: video(d, codec="mpeg4", extra=("-q:v", "9")), "unsupported_video"),
        (lambda d: video(d, seconds=601, sound=False,
                         source="color=black:size=64x64:rate=1:duration=601"), "too_long"),
        (lambda d: b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n", "unreadable_video"),
        (lambda d: b"ffconcat version 1.0\nfile /etc/passwd\n", "unreadable_video"),
    ],
)  # fmt: skip
def test_anything_else_is_refused(tmp_path: Path, make: Callable[[Path], bytes], why: str) -> None:
    with pytest.raises(VideoFailed, match=why):
        VideoReader(tmp_path / "work").clean(make(tmp_path))


@confined_only
@needs_ffmpeg
def test_pictures_are_spread_over_the_video_and_small(tmp_path: Path) -> None:
    raw = video(tmp_path, size="1280x720", seconds=4)
    frames, about = VideoReader(tmp_path / "work").frames(raw, 4, never)
    assert [round(f.at_seconds) for f in frames] == [0, 2, 2, 4]
    assert about.width == 1280
    for frame in frames:
        _, info = sanitize_png(frame.png)
        assert (info.width, info.height) == (768, 432)
    assert len({f.png for f in frames}) == 4


@confined_only
@needs_ffmpeg
def test_a_picture_the_sound_and_a_cut(tmp_path: Path) -> None:
    reader = VideoReader(tmp_path / "work")
    raw = video(tmp_path, size="1280x720", seconds=4)
    _, info = sanitize_png(reader.picture(raw, 4.0, never))  # the very end still gives one
    assert (info.width, info.height) == (1280, 720)
    sound = reader.sound(raw, 1.0, 3.0, never)
    _, heard = check_wav(sound.wav)
    assert (heard.rate, heard.channels, sound.truncated) == (16_000, 1, False)
    assert 1.8 < sound.seconds < 2.2
    part, _ = reader.cut(raw, 1.0, 3.0, False, 480, never)
    _, about = reader.clean(part)
    assert (about.width, about.height, about.has_sound) == (854, 480, False)
    assert 1.8 < about.seconds < 2.2
    with pytest.raises(VideoFailed, match="bad_times"):
        reader.cut(raw, 9.0, None, True, None, never)
    with pytest.raises(VideoFailed, match="no_sound"):
        reader.sound(video(tmp_path, sound=False), 0, None, never)


@confined_only
@needs_ffmpeg
def test_the_step_runs_two_programs_and_reaches_nothing(tmp_path: Path) -> None:
    home = tmp_path / "home"
    (home / ".config" / "mcp-pel").mkdir(parents=True)
    probe = run_confined(
        ["pel_core.sandbox.video_step", "--mode", "clean", "--probe", "--probe-home", str(home)],
        {}, work_root=tmp_path, memory_mib=2048, cpu_seconds=30, max_tasks=64, cgroup=True,
        timeout_seconds=60, should_cancel=never,
    )  # fmt: skip
    assert (probe.pop("run_ffmpeg"), probe.pop("run_ffprobe")) == ("allowed", "allowed")
    assert len(probe) == 7
    assert all(seen.startswith("blocked") for seen in probe.values()), probe


def test_times_are_whole_milliseconds_and_both_tools_need_a_write_permit() -> None:
    tools = {c.name: c for c in RECORDED_VIDEO_CAPABILITIES}
    assert set(tools) == {"analyze_video", "process_video"}
    assert all(c.side_effect is SideEffectClass.PRIVATE_WRITE for c in tools.values())
    asked: Any = tools["process_video"].input_schema["properties"]
    assert asked["start_ms"]["type"] == asked["end_ms"]["type"] == "integer"  # signed requests


# --- the jobs ------------------------------------------------------------------------------------

VIDEO_ID = "art-" + "a" * 32


class Store:
    def __init__(self, label: str = "L2", days: int = 30, media_type: str = "video/mp4") -> None:
        self.now = datetime.now(UTC)
        self.record: ArtifactRecord | None = ArtifactRecord(
            VIDEO_ID, media_type, 3, "s", label, self.now, self.now + timedelta(days=days)
        )
        self.kept: list[dict[str, Any]] = []

    def describe(self, ctx: Any, artifact_id: str) -> ArtifactRecord | None:
        return self.record if artifact_id == VIDEO_ID else None

    def read(self, ctx: Any, artifact_id: str) -> bytes | None:
        return b"mp4"

    def put(self, ctx: Any, data: bytes, **how: Any) -> ArtifactRecord:
        self.kept.append({"data": data, **how})
        return ArtifactRecord("art-" + "b" * 32, how["media_type"], len(data), "s", how["label"],
                              self.now, self.now + how["ttl"])  # fmt: skip


class Reader:
    """Stands in for the confined step."""

    def __init__(self, has_sound: bool = True) -> None:
        self.about = About(12.0, 640, 360, has_sound)
        self.asked: list[Any] = []
        self.fail: str | None = None

    def clean(self, mp4: bytes) -> tuple[bytes, About]:
        raise AssertionError("not used by a job")

    def frames(self, mp4: bytes, count: int, stop: Any) -> tuple[list[Frame], About]:
        if self.fail:
            raise VideoFailed(self.fail)
        return [Frame(float(n), solid(8, 8, (n, n, n))) for n in range(count)], self.about

    def picture(self, mp4: bytes, at: float, stop: Any) -> bytes:
        self.asked.append(at)
        return b"png"

    def sound(self, mp4: bytes, start: float, end: float | None, stop: Any) -> Sound:
        return Sound(build_wav(b"\1\0" * 16_000, 16_000), 1.0, False)

    def cut(self, mp4: bytes, start: float, end: float | None, *rest: Any) -> tuple[bytes, About]:
        self.asked.append((start, end, *rest[:2]))
        return b"part", self.about


def analyze(
    monkeypatch: pytest.MonkeyPatch, replies: list[str], store: Store, reader: Reader,
    speech: Any = None, **request: Any,
) -> tuple[Any, list[dict[str, Any]]]:  # fmt: skip
    asked: list[dict[str, Any]] = []

    def model(self: Any, job: Any, grant: Any, stop: Any, operation: str, body: Any) -> Any:
        assert operation == "ollama.chat"
        assert "format" not in body  # plain text (ADR-0049)
        asked.append(body)
        return {"text": replies[min(len(asked), len(replies)) - 1]}

    monkeypatch.setattr(AnalyzeVideo, "_call", model)
    job = session_job()
    object.__setattr__(job, "request", {"artifact_id": VIDEO_ID, "frames": 3, **request})
    handler = AnalyzeVideo(None, reader, store, Owners(), speech)  # type: ignore[arg-type]
    return handler(job, never, GRANT), asked


def test_each_picture_is_described_and_then_summed_up_with_the_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    replies = ["A red cup.", "A hand lifts it.", "The cup is gone.", "Someone takes a cup."]
    found, asked = analyze(monkeypatch, replies, Store(), Reader(), FakeSpeech(),
                           question="Where is the cup?")  # fmt: skip
    assert [m["description"] for m in found["moments"]] == replies[:3]
    assert found["summary"] == "Someone takes a cup."
    assert found["words"] == "average engineering salary"
    assert (found["label"], found["model_read"], found["unread_moments"]) == ("L2", True, 0)
    pictures = [m for body in asked for m in body["messages"] if m.get("images")]
    assert len(pictures) == 3  # one at a time, and none with the summary
    last = asked[-1]["messages"][-1]["content"]
    assert "[1.0 s] A hand lifts it." in last
    assert "Where is the cup?" in last
    assert "average engineering salary" in last
    assert all(body["messages"][0]["content"] == SYSTEM for body in asked)


def test_a_restricted_video_is_never_shown_to_a_model(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(HandlerFailed, match="label_not_releasable"):
        analyze(monkeypatch, ["x"], Store("L3"), Reader())
    with pytest.raises(HandlerFailed, match="artifact_not_found"):
        analyze(monkeypatch, ["x"], Store(media_type="image/png"), Reader())


def test_one_bad_picture_or_bad_sound_does_not_lose_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deaf = FakeSpeech()
    deaf.fail = SpeechFailed("speech_failed")
    found, _ = analyze(monkeypatch, [":[", "A door.", "A\x00 dog\n" + "x" * 900, "..."],
                       Store(), Reader(), deaf)  # fmt: skip
    assert (len(found["moments"]), found["unread_moments"]) == (2, 1)
    assert found["moments"][1]["description"].startswith("A dog x")
    assert len(found["moments"][1]["description"]) == 300
    assert (found["summary"], found["words"], found["has_sound"]) == (None, None, True)
    with pytest.raises(HandlerFailed, match="unusable_model_output"):
        analyze(monkeypatch, [":["], Store(), Reader())
    broken = Reader()
    broken.fail = "unreadable_video"
    with pytest.raises(HandlerFailed, match="video_unreadable_video"):
        analyze(monkeypatch, ["x"], Store(), broken)


def process(store: Store, reader: Reader, owners: Any = None, **request: Any) -> Any:
    job = session_job()
    object.__setattr__(job, "request", {"artifact_id": VIDEO_ID, **request})
    handler = ProcessVideo(reader, store, owners or Owners(), lambda: store.now)  # type: ignore[arg-type]
    return handler(job, never, GRANT)


def test_a_part_keeps_the_label_and_never_outlives_the_video() -> None:
    store, reader = Store("L3", days=2), Reader()
    made = process(store, reader, operation="cut", start_ms=2000, end_ms=5000, max_height=480)
    assert made["label"] == "L3"
    assert (made["media_type"], made["duration_seconds"]) == ("video/mp4", 3)
    assert reader.asked == [(2.0, 5.0, True, 480)]
    assert (store.kept[0]["label"], store.kept[0]["ttl"]) == ("L3", timedelta(days=2))
    picture = process(Store(), reader, operation="picture", start_ms=1500)
    assert (picture["media_type"], picture["duration_seconds"]) == ("image/png", None)
    longer = Store(days=30)
    sound = process(longer, reader, operation="sound")
    assert (sound["media_type"], sound["duration_seconds"]) == ("audio/wav", 1.0)
    assert longer.kept[0]["ttl"] == timedelta(days=7)


def test_nothing_is_kept_when_the_right_or_the_video_is_gone() -> None:
    store = Store()
    with pytest.raises(HandlerFailed, match="not_authorized"):
        process(store, Reader(), Owners(fail_after=1), operation="picture")

    class Deleting(Reader):
        def picture(self, mp4: bytes, at: float, stop: Any) -> bytes:
            store.record = None
            return b"png"

    with pytest.raises(HandlerFailed, match="artifact_not_found"):
        process(store, Deleting(), operation="picture")
    assert store.kept == []
