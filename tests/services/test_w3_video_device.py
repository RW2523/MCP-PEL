"""W3 video on this DGX Spark (ADR-0038): Wan 2.2 TI2V 5B in MCP-PEL's ComfyUI, through the
gateway, the job worker and the confined step, from the reviewed templates. Text-to-video at
480p and 720p, image-to-video from a stored synthetic PNG, each checked as an MP4 and fetched
back through the managed viewer. Records time and memory. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import subprocess
import threading
import time
from typing import Any

import pytest

from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.media import check_mp4
from pel_core.media.synthetic import split
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_viewer import Person, store

pytestmark = pytest.mark.spark


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-comfyui" in out.split()


def available_gib() -> float:
    for line in open("/proc/meminfo"):  # noqa: SIM115 - one line, read-only
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) / 1048576
    return 0.0


def make(
    live: LiveReal, token: str, tool: str, arguments: dict[str, Any]
) -> tuple[dict[str, Any], float]:
    started = time.monotonic()
    body = live.call(token, tool, arguments)["structuredContent"]
    while body.get("state") not in {"succeeded", "failed", "canceled", "timed_out"}:
        assert time.monotonic() - started < 2400, body
        time.sleep(3)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    assert body["state"] == "succeeded", body
    done = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return dict(done["result"]), time.monotonic() - started


def test_videos_from_the_real_model(
    real_settings: Settings, tokens: Tokens, identities: dict[str, Any]
) -> None:
    assert not running(), "stop mcp-pel-comfyui first; this test owns its lifecycle"
    assert ComfyUIAdapter().video_installed(), "the Wan 2.2 files are not installed"
    settings = real_settings.model_copy(update={"enable_viewer": True})
    server = serve(build_real_gateway(settings, adapters={"comfyui": ComfyUIAdapter()}), settings)
    live = next(server)
    lowest = [available_gib()]
    before = lowest[0]
    watching = True

    def watch() -> None:
        while watching:
            lowest.append(available_gib())
            time.sleep(1)

    threading.Thread(target=watch, daemon=True).start()
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        runs = [
            ("generate_video", {"prompt": "A synthetic red paper boat drifting on calm blue water, "
                                "soft daylight", "resolution": "480p", "duration_seconds": 3,
                                "fps": 24, "seed": 11}),
            ("generate_video", {"prompt": "A synthetic lighthouse on a cliff at sunset, waves "
                                "rolling in, slow camera pan", "resolution": "720p",
                                "duration_seconds": 5, "fps": 24, "seed": 12}),
        ]  # fmt: skip
        start = store(live, token, split(256, 256, (200, 40, 40), (40, 40, 200)))
        runs.append(("generate_video_from_image", {
            "artifact_id": start, "prompt": "The red and blue halves slowly swirl together",
            "resolution": "480p", "aspect_ratio": "1:1", "duration_seconds": 2, "fps": 16,
            "seed": 13}))  # fmt: skip
        for tool, arguments in runs:
            # A 720p clip takes minutes: sign in again for each run and each fetch, as a person
            # would (tokens and viewer sessions are short-lived on purpose).
            token = tokens.password("pel-test-runner", "analyst-a")
            result, seconds = make(live, token, tool, arguments)
            viewer = Person(live, identities, "analyst-a")
            content = viewer.get(f"/api/artifacts/{result['artifact_id']}/content")
            assert content.status_code == 200
            assert content.headers["content-type"] == "video/mp4"
            info = check_mp4(content.content)
            print(f"\n{tool} {arguments['resolution']} {arguments.get('aspect_ratio', '16:9')} "
                  f"{result['duration_seconds']} s at {result['fps']} fps "
                  f"({result['width']}x{result['height']}, {result['frames']} frames): "
                  f"{seconds:.0f} s, {len(content.content) / 1e6:.2f} MB, {info.brand}")  # fmt: skip
    finally:
        watching = False
        next(server, None)
        print(f"MemAvailable before {before:.1f} GiB, lowest {min(lowest):.1f} GiB "
              f"(up to {before - min(lowest):.1f} GiB in use)")  # fmt: skip
    assert not running()
