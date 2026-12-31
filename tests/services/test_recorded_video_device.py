"""ADR-0051 on this DGX Spark: a short made-up film with two different halves, looked at by the real
Qwen4 vision model through the gateway, the confined reading step and MCP-PEL's own Ollama.
Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import Tokens, serve
from tests.services.test_f1_documents_device import finish, store
from tests.services.test_p5_vision_device import running
from tests.videotools import run

pytestmark = pytest.mark.spark


def film(folder: Path) -> bytes:
    """Four seconds of a red picture, then four seconds of a blue one with a white square."""
    target = folder / "halves.mp4"
    run("-f", "lavfi", "-i", "color=c=red:size=640x360:rate=12:duration=4",
        "-f", "lavfi", "-i", "color=c=blue:size=640x360:rate=12:duration=4",
        "-filter_complex",
        "[1]drawbox=x=220:y=80:w=200:h=200:color=white:t=fill[b];[0][b]concat=n=2:v=1:a=0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(target))  # fmt: skip
    return target.read_bytes()


def test_the_real_model_sees_what_changes_in_a_film(
    real_settings: Settings, tokens: Tokens, tmp_path: Path
) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    gateway = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        artifact = store(live, token, "video/mp4", film(tmp_path))
        started = time.monotonic()
        body = live.call(token, "analyze_video", {
            "artifact_id": artifact, "question": "Which two colours fill the picture, in order?",
        })["structuredContent"]  # fmt: skip
        seen = finish(live, token, body)
        print(f"\nvideo ({time.monotonic() - started:.0f} s incl. cold start): {seen}")
        assert seen["state"] == "succeeded", seen
        words = json.dumps(seen["result"]).casefold()
        assert "red" in words
        assert "blue" in words
    finally:
        server.close()
    assert not running()
