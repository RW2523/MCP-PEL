"""A1 on this DGX Spark (ADR-0050): the real Kokoro and Parakeet models, on the processor, in the
confined step with its systemd limits, through the gateway. Synthetic sentences only. No GPU and no
model server. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import time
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
