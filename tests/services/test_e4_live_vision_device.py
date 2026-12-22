"""E4 live vision on this DGX Spark (ADR-0024): MCP-PEL's own Ollama with Qwen4 (vision) observes
frames posted through the managed viewer. Measures per-frame latency and how many frames a
person's camera can feed before frames are skipped. Opt-in: ``make spark-smoke``. Synthetic
frames only (solid-colour PNGs).
"""

from __future__ import annotations

import statistics
import subprocess
import time
from typing import Any

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.pngtools import solid
from tests.services.conftest import Tokens, serve
from tests.services.test_e4_live_vision import Camera, settle, start, wait_running

pytestmark = pytest.mark.spark
COLOURS = [(220, 30, 30), (30, 200, 40), (30, 60, 220), (240, 220, 40)]


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-ollama" in out.split()


def test_live_vision_with_the_real_model(
    real_settings: Settings, tokens: Tokens, identities: dict[str, Any]
) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    settings = real_settings.model_copy(update={"enable_viewer": True, "enable_live_vision": True})
    gateway = build_real_gateway(settings, adapters={"ollama": OllamaAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        started = time.monotonic()
        session = start(live, token, focus="What colour fills the picture?", minutes=5)
        deadline = time.monotonic() + 600
        while (
            live.call(token, "get_job_status", {"job_id": session})["structuredContent"]["state"]
            != "running"
        ):
            assert time.monotonic() < deadline
            time.sleep(1)
        wait_running(live, token, session)
        camera = Camera(live, identities, "analyst-a")
        # The model loads on the session's first request (about 90 s cold): wait for one
        # observation before measuring.
        while not live.call(token, "get_vision_observations", {"session_id": session})[
            "structuredContent"
        ]["observations"]:
            assert time.monotonic() < deadline, "no observation within 10 minutes"
            camera.push(session, solid(256, 256, COLOURS[0]))
            time.sleep(2)
        print(f"first observation after {time.monotonic() - started:.0f} s (model load)")
        before = live.call(token, "get_vision_observations", {"session_id": session})[
            "structuredContent"
        ]
        # The person's camera at 2 frames a second for 30 s, as fast as the server accepts.
        posted, began = 0, time.monotonic()
        while time.monotonic() - began < 30:
            colour = COLOURS[posted % len(COLOURS)]
            if camera.push(session, solid(256, 256, colour)) == 202:
                posted += 1
            time.sleep(0.5)
        time.sleep(8)  # let the last frame finish
        seen = live.call(token, "get_vision_observations", {"session_id": session})[
            "structuredContent"
        ]
        processed = seen["frames_processed"] - before["frames_processed"]
        skipped = seen["frames_skipped"] - before["frames_skipped"]
        received = seen["frames_received"] - before["frames_received"]
        first = before["observations"][-1]["seq"]
        latencies = [o["latency_ms"] for o in seen["observations"] if o["seq"] > first]
        print(f"posted {posted}; received {received}, processed {processed}, skipped {skipped}")
        if latencies:
            print(f"latency per frame: median {statistics.median(latencies)} ms, "
                  f"max {max(latencies)} ms; {processed / 30:.2f} frames/s")  # fmt: skip
        for observation in seen["observations"][-3:]:
            print(f"  {observation['caption']!r} / {observation['answer']!r}")
        assert received == posted
        assert processed >= 5
        assert processed + skipped <= posted + 1  # the frame in flight at the start
        assert all(len(o["caption"]) <= 300 for o in seen["observations"])
        live.call(token, "stop_vision_session", {"session_id": session})
        assert settle(live, token, session, timeout=60)["state"] == "canceled"
    finally:
        server.close()
