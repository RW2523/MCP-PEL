"""A1 speech against the real stack (ADR-0050): recordings and spoken files through MCP, voice
sessions through the workspace. The speech models are a stand-in here; the real ones run in
``test_a1_speech_device.py``. The point is who may do what, and that nothing said is kept."""

from __future__ import annotations

import base64
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.gateway.app import build_real_gateway
from pel_core.media import build_wav
from pel_core.settings import Settings
from pel_core.speech.engine import SpeechFailed
from tests.services.conftest import LiveReal, Tokens, new_grant, serve
from tests.services.test_p8_viewer import Person as Viewer
from tests.services.test_w1_workspace import Person
from tests.unit.test_a1_speech import FakeSpeech, fmt, riff, tone

pytestmark = pytest.mark.services
FINISHED = {"succeeded", "failed", "canceled", "timed_out"}
SAID = "average engineering salary"
WAV_FILE = build_wav(tone(), 16_000)


@pytest.fixture
def speech() -> FakeSpeech:
    return FakeSpeech()


@pytest.fixture
def live(real_settings: Settings, speech: FakeSpeech) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(
        update={"enable_speech": True, "enable_workspace": True, "enable_viewer": True}
    )
    yield from serve(build_real_gateway(settings, speech=speech), real_settings)


def relay(person: Person, name: str, arguments: dict[str, Any] | None = None) -> httpx2.Response:
    return person.request("POST", f"/api/v1/tools/{name}", arguments or {})


def sound(person: Person, path: str, wav: bytes, **headers: str) -> httpx2.Response:
    assert person.session is not None
    sent = {"Cookie": person.cookie, "Origin": person.origin, "Content-Type": "audio/wav",
            "X-PEL-CSRF": person.session.csrf, **headers}  # fmt: skip
    with httpx2.Client(timeout=30) as http:
        return http.post(person.base + path, headers=sent, content=wav)


def store(live: LiveReal, token: str, wav: bytes, label: str = "L2") -> dict[str, Any]:
    body = live.call(token, "store_artifact", {
        "media_type": "audio/wav", "content_base64": base64.b64encode(wav).decode(),
        "label": label})  # fmt: skip
    return dict(body)


def finish(live: LiveReal, token: str, job: dict[str, Any]) -> dict[str, Any]:
    until = time.monotonic() + 20
    while job["state"] not in FINISHED and time.monotonic() < until:
        time.sleep(0.1)
        job = live.call(token, "get_job_result", {"job_id": job["job_id"]})["structuredContent"]
        job = job if "state" in job else {"job_id": job, "state": "queued"}
    return job


def talking(person: Person, minutes: int = 1) -> str:
    started = relay(person, "start_voice_session", {"minutes": minutes, "voice": "gb_emma"})
    assert started.status_code == 200, started.text
    session = str(started.json()["session_id"])
    until = time.monotonic() + 15
    while not any(s["session_id"] == session
                  for s in person.get("/api/v1/voice").json()["sessions"]):  # fmt: skip
        assert time.monotonic() < until, "the session did not start"
        time.sleep(0.05)
    return session


def test_a_recording_is_stored_clean_written_down_and_played_only_in_the_viewer(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], speech: FakeSpeech
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    named = riff((b"LIST", b"INFOIART\x05\0\0\0Jane\0\0"), (b"fmt ", fmt()), (b"data", tone()))
    recording = store(live, token, named)["structuredContent"]["artifact_id"]
    done = finish(live, token,
                  live.call(token, "transcribe_audio", {"artifact_id": recording})
                  ["structuredContent"])  # fmt: skip
    assert done["result"] == {"artifact_id": recording, "text": SAID, "truncated": False,
                              "duration_seconds": 1.0, "label": "L2"}  # fmt: skip
    assert speech.heard == [WAV_FILE]  # the rebuilt file, without the name

    viewer = Viewer(live, identities, "analyst-a")
    played = viewer.get(f"/api/artifacts/{recording}/content")
    assert played.headers["content-type"] == "audio/wav"
    assert played.content == WAV_FILE
    with httpx2.Client(timeout=10) as http:
        part = http.get(f"{viewer.base}/api/artifacts/{recording}/content",
                        headers={"Cookie": viewer.cookie, "Range": "bytes=0-3"})  # fmt: skip
    assert (part.status_code, part.content, part.headers["content-type"]) == (
        206, b"RIFF", "audio/wav")  # fmt: skip

    # Someone else's recording, a picture or a text looks like no recording at all.
    other = tokens.password("pel-test-runner", "employee-a")
    refused = live.call(other, "transcribe_audio", {"artifact_id": recording})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    note = live.call(token, "store_artifact", {
        "media_type": "text/plain", "content_base64": base64.b64encode(b"note").decode()})  # fmt: skip
    refused = live.call(token, "transcribe_audio",
                        {"artifact_id": note["structuredContent"]["artifact_id"]})  # fmt: skip
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    # Restricted recordings are never given to a model.
    secret = store(live, token, WAV_FILE, "L3")["structuredContent"]["artifact_id"]
    failed = finish(live, token,
                    live.call(token, "transcribe_audio", {"artifact_id": secret})
                    ["structuredContent"])  # fmt: skip
    assert (failed["state"], failed["error_code"]) == ("failed", "label_not_releasable")
    assert len(speech.heard) == 1
    # Something that only calls itself a WAV is not stored.
    assert store(live, token, b"ID3 an mp3")["isError"] is True


def test_a_text_becomes_a_private_sound_file(
    live: LiveReal, tokens: Tokens, identities: dict[str, Any], speech: FakeSpeech
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    words = "Synthetic announcement A1-SPOKEN."
    made = finish(live, token,
                  live.call(token, "generate_audio",
                            {"text": words, "voice": "gb_george", "speed_percent": 90})
                  ["structuredContent"])  # fmt: skip
    assert made["state"] == "succeeded", made
    assert speech.said == [(words, "gb_george", 90)]
    artifact = made["result"]["artifact_id"]
    assert set(made["result"]) == {"artifact_id", "voice", "duration_seconds"}  # never the sound
    viewer = Viewer(live, identities, "analyst-a")
    assert viewer.get(f"/api/artifacts/{artifact}/content").content[:4] == b"RIFF"
    stranger = Viewer(live, identities, "employee-a")
    assert stranger.get(f"/api/artifacts/{artifact}/content").status_code == 404
    bad = live.call(token, "generate_audio", {"text": words, "voice": "someone_i_know"})
    assert bad["structuredContent"]["code"] == "INVALID_SCHEMA"  # stock voices only


def test_a_voice_turn_gives_words_back_and_keeps_none_of_them(
    live: LiveReal, identities: dict[str, Any], app_engine: Engine, migrator: Engine,
    speech: FakeSpeech, caplog: pytest.LogCaptureFixture,
) -> None:  # fmt: skip
    person = Person(live, identities, "analyst-a")
    assert person.get("/api/v1/session").json()["voice"] is True
    page = httpx2.get(f"{person.base}/")
    if page.status_code == 200:  # the pages are built
        assert "microphone=(self)" in page.headers["permissions-policy"]
        assert "camera=()" in page.headers["permissions-policy"]
    session = talking(person)
    heard = sound(person, f"/api/v1/voice/{session}/listen", WAV_FILE)
    assert heard.json() == {"text": SAID, "seconds": 1.0}
    aloud = person.request("POST", f"/api/v1/voice/{session}/speak", {"text": "A1-ANSWER-WORDS"})
    assert (aloud.headers["content-type"], aloud.headers["cache-control"]) == (
        "audio/wav", "no-store")  # fmt: skip
    assert speech.said == [("A1-ANSWER-WORDS", "gb_emma", 100)]

    # Refused before the model: no CSRF, not sound, too long, too big, bad text.
    path = f"/api/v1/voice/{session}"
    assert sound(person, f"{path}/listen", WAV_FILE, **{"X-PEL-CSRF": "x"}).status_code == 403
    assert sound(person, f"{path}/listen", b"ID3 no sound").status_code == 415
    assert sound(person, f"{path}/listen", build_wav(bytes(8_000 * 2 * 61), 8_000)
                 ).status_code == 413  # fmt: skip
    assert sound(person, f"{path}/listen", bytes(8_000_000)).status_code == 413
    for bad in ({"text": ""}, {"text": "x" * 1501}, {"text": "a\0b"}, {"text": "a", "voice": "x"},
                {"text": "a", "speed_percent": 400}, ["a"]):  # fmt: skip
        assert person.request("POST", f"{path}/speak", bad).status_code == 422, bad
    speech.fail = SpeechFailed("speech_failed")
    assert sound(person, f"{path}/listen", WAV_FILE).json()["error"] == "speech_failed"
    speech.fail = None
    assert sound(person, f"{path}/listen", WAV_FILE).status_code == 200  # and it goes on

    # Someone else's session looks like none, to read, use or stop.
    stranger = Person(live, identities, "employee-a")
    assert stranger.get("/api/v1/voice").json() == {"sessions": []}
    assert sound(stranger, f"{path}/listen", WAV_FILE).status_code == 404
    assert relay(stranger, "stop_voice_session", {"session_id": session}).status_code == 403
    assert session not in str(relay(stranger, "list_my_jobs").json())

    assert relay(person, "stop_voice_session", {"session_id": session}).status_code == 200
    until = time.monotonic() + 10
    while person.get("/api/v1/voice").json()["sessions"]:
        assert time.monotonic() < until
        time.sleep(0.05)
    assert sound(person, f"{path}/listen", WAV_FILE).status_code == 404  # stopped is stopped

    # Neither the words heard nor the words spoken are in the job, the audit log or our logs.
    with migrator.connect() as db:
        job = str(db.execute(text("SELECT to_jsonb(j) FROM pel.jobs j WHERE id = :i"),
                             {"i": session}).scalar_one())  # fmt: skip
        audit = str(db.execute(text(
            "SELECT jsonb_agg(to_jsonb(a)) FROM (SELECT * FROM pel.audit_events "
            "ORDER BY seq DESC LIMIT 200) a")).scalar_one())  # fmt: skip
    for words in (SAID, "A1-ANSWER-WORDS"):
        assert words not in job
        assert words not in audit
        assert words not in caplog.text
    assert "workspace_voice" in audit


def test_a_withdrawn_grant_ends_the_voice_session(
    live: LiveReal, identities: dict[str, Any], migrator: Engine, speech: FakeSpeech
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    person = Person(live, identities, "analyst-a")
    session = talking(person)
    with migrator.begin() as db:
        db.execute(text("UPDATE pel.grants SET revoked_at = now() WHERE id = :g"), {"g": grant})
    answer = sound(person, f"/api/v1/voice/{session}/listen", WAV_FILE)
    assert answer.status_code in {403, 404, 410}, answer.text
    assert speech.heard == []
    until = time.monotonic() + 10
    while person.get("/api/v1/voice").json().get("sessions"):
        assert time.monotonic() < until
        time.sleep(0.1)


def test_the_speech_models_are_listed_for_those_who_may_use_them(
    live: LiveReal, tokens: Tokens
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    models = live.call(token, "list_models", {})["structuredContent"]["models"]
    mine = {m["id"]: m for m in models if m["application"] == "sherpa-onnx"}
    assert set(mine) == {"parakeet-tdt-0.6b-v3-int8", "kokoro-82m-v1.0"}
    assert mine["parakeet-tdt-0.6b-v3-int8"]["licence"].startswith("CC-BY-4.0")
    status = live.call(token, "get_model_status", {"model": "kokoro-82m-v1.0"})
    assert status["structuredContent"]["reason"] == "loaded_when_used"


def test_speech_is_off_unless_switched_on(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    listing = live_real.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token).json()
    names = {t["name"] for t in listing["result"]["tools"]}
    assert not names & {"transcribe_audio", "generate_audio", "start_voice_session"}


def test_the_gateway_does_not_start_with_speech_on_and_its_files_missing(
    real_settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from pel_core.gateway import app
    from pel_core.speech.engine import SpeechEngine

    monkeypatch.setattr(app, "SpeechEngine", lambda: SpeechEngine(tmp_path))
    with pytest.raises(app.StartupError, match="speech"):
        build_real_gateway(real_settings.model_copy(update={"enable_speech": True}))
