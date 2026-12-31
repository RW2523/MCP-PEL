"""A1 on this DGX Spark (ADR-0050): the real Kokoro and Parakeet models, on the processor, in the
confined step with its systemd limits, through the gateway. Synthetic sentences only. No GPU and no
model server. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from pel_core.gateway.app import build_real_gateway
from pel_core.sandbox.speech_step import MAX_SPEAK_CHARS
from pel_core.settings import Settings
from pel_core.speech.engine import SpeechEngine
from pel_core.system.heat import read_zone_celsius
from tests.services.conftest import Tokens, serve
from tests.services.test_a1_speech import finish, relay, sound, talking
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.spark
SENTENCE = "The meeting is on Tuesday at ten o'clock, in the small room next to the kitchen."
WORDS = ("meeting", "tuesday", "small room", "kitchen")


def test_real_models_speak_write_down_and_hold_a_conversation(
    real_settings: Settings, tokens: Tokens, identities: dict[str, Any]
) -> None:
    settings = real_settings.model_copy(update={"enable_speech": True, "enable_workspace": True})
    server = serve(build_real_gateway(settings), real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        for voice in ("us_heart", "gb_george"):
            started = time.monotonic()
            made = finish(live, token,
                          live.call(token, "generate_audio", {"text": SENTENCE, "voice": voice})
                          ["structuredContent"])  # fmt: skip
            spoke = time.monotonic() - started
            assert made["state"] == "succeeded", made
            started = time.monotonic()
            read = finish(live, token,
                          live.call(token, "transcribe_audio",
                                    {"artifact_id": made["result"]["artifact_id"]})
                          ["structuredContent"])  # fmt: skip
            assert read["state"] == "succeeded", read
            print(f"\n{voice}: {made['result']['duration_seconds']} s of sound in {spoke:.1f} s, "
                  f"written down in {time.monotonic() - started:.1f} s: "
                  f"{read['result']['text']!r}")  # fmt: skip
            for word in WORDS:
                assert word in read["result"]["text"].lower()

        person = Person(live, identities, "analyst-a")
        session = talking(person)
        started = time.monotonic()
        aloud = person.request("POST", f"/api/v1/voice/{session}/speak", {"text": SENTENCE})
        spoke = time.monotonic() - started
        assert aloud.status_code == 200, aloud.text
        started = time.monotonic()
        heard = sound(person, f"/api/v1/voice/{session}/listen", aloud.content)
        print(f"voice turn: spoken in {spoke:.1f} s, written down in "
              f"{time.monotonic() - started:.1f} s: {heard.json()}")  # fmt: skip
        assert all(word in heard.json()["text"].lower() for word in WORDS)
        silence = sound(person, f"/api/v1/voice/{session}/listen",
                        aloud.content[:44] + bytes(len(aloud.content) - 44))  # fmt: skip
        assert silence.json()["text"] == ""  # it does not invent words
        assert relay(person, "stop_voice_session", {"session_id": session}).status_code == 200
    finally:
        server.close()


RAIN = (
    "Rain begins when the sun warms the sea and water rises into the air as vapour. High above "
    "the ground the air is colder, so the vapour turns into very small drops. The drops gather "
    "around dust and form a cloud. Inside the cloud they bump into each other and grow. When they "
    "are too heavy for the air to hold, they fall. Some of them pass through warm air and arrive "
    "as rain. Others stay frozen and arrive as snow or hail. The water then runs into rivers and "
    "lakes, and part of it sinks into the soil. Plants drink some of it and give it back to the "
    "air through their leaves. In the end most of it reaches the sea, and the circle starts again."
)
SAY = Path(__file__).parents[2] / "console/src/workspace/say.ts"


def page_parts(words: str) -> list[str]:
    """The parts the workspace page would ask for, cut by the page's own code."""
    script = (f"import {{ parts, spoken }} from {json.dumps(str(SAY))};"
              f"console.log(JSON.stringify(parts(spoken({json.dumps(words)}))));")  # fmt: skip
    done = subprocess.run(  # noqa: S603 - a fixed script over this file's own text
        ["node", "--experimental-strip-types", "--input-type=module", "-e", script],  # noqa: S607
        capture_output=True, text=True, check=True, timeout=30,
    )  # fmt: skip
    return [str(part) for part in json.loads(done.stdout)]


def test_an_answer_read_in_parts_starts_soon_and_does_not_stop_between_them(
    real_settings: Settings, identities: dict[str, Any]
) -> None:
    settings = real_settings.model_copy(update={"enable_speech": True, "enable_workspace": True})
    server = serve(build_real_gateway(settings), real_settings)
    live = next(server)
    hottest, over = [0.0], threading.Event()

    def watch() -> None:
        while not over.wait(0.25):
            hottest.append(read_zone_celsius() or 0.0)

    watcher = threading.Thread(target=watch, daemon=True)
    try:
        person = Person(live, identities, "analyst-a")
        session = talking(person, 2)
        pieces = page_parts(RAIN)
        assert " ".join(pieces) == RAIN
        watcher.start()
        begun = time.monotonic()
        first = ends = longest_gap = 0.0
        for number, piece in enumerate(pieces):
            assert max(hottest) < 80, "too hot: stopped"
            aloud = person.request("POST", f"/api/v1/voice/{session}/speak", {"text": piece})
            assert aloud.status_code == 200, aloud.text
            here = time.monotonic() - begun
            seconds = (len(aloud.content) - 44) / 48_000  # 24 kHz, 16-bit, one channel
            if number == 0:
                first = ends = here
            gap = max(0.0, here - ends)
            longest_gap = max(longest_gap, gap)
            ends = max(ends, here) + seconds
            print(f"\n{len(piece):4d} characters ready at {here:5.1f} s, plays {seconds:5.1f} s, "
                  f"silence before it {gap:.1f} s", end="")  # fmt: skip
        print(f"\nfirst sound after {first:.1f} s, all made after {here:.1f} s, "
              f"hottest {max(hottest):.0f} °C")  # fmt: skip
        assert first < 6
        assert longest_gap < 0.5
        assert 0 < max(hottest) < 70
        assert relay(person, "stop_voice_session", {"session_id": session}).status_code == 200
    finally:
        over.set()
        server.close()


def test_the_longest_text_does_not_heat_the_board() -> None:
    """On the fast cores a shorter text took the board to 84 °C (2026-12-30)."""
    text = (SENTENCE + " ") * 40
    hottest = [0.0]

    def watch() -> bool:
        hottest.append(read_zone_celsius() or 0.0)
        return hottest[-1] >= 80  # stop here: the test has failed already

    engine = SpeechEngine()
    made = engine.speak(text[:MAX_SPEAK_CHARS], "us_heart", 100, watch)
    read = engine.transcribe(made.wav, watch)
    print(f"\n{made.seconds} s of sound, hottest {max(hottest):.0f} °C")
    assert made.seconds > 60
    assert "kitchen" in read.text
    assert 0 < max(hottest) < 70
