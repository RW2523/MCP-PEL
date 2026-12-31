"""W3 video on this DGX Spark (ADR-0038): Wan 2.2 TI2V 5B in MCP-PEL's ComfyUI, through the
gateway, the job worker and the confined step, from the reviewed templates. Text-to-video and
image-to-video (from a picture made just before) at 480p only: 720p stays off after two freezes, each checked as an MP4 and fetched
back through the managed viewer. Records time and memory. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.media import check_mp4
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_viewer import Person

pytestmark = pytest.mark.spark


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-comfyui" in out.split()


def available_gib() -> float:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable"):
            return int(line.split()[1]) / 1048576
    return 0.0


def make(
    live: LiveReal, sign_in: Callable[[], str], tool: str, arguments: dict[str, Any]
) -> tuple[dict[str, Any], float]:
    started = time.monotonic()
    body = live.call(sign_in(), tool, arguments)["structuredContent"]
    while body.get("state") not in {"succeeded", "failed", "canceled", "timed_out"}:
        assert time.monotonic() - started < 2400, body
        time.sleep(3)
        # Signed in again each time: a long clip outlasts one five-minute token.
        body = live.call(sign_in(), "get_job_status", {"job_id": body["job_id"]})[
            "structuredContent"
        ]
    assert body["state"] == "succeeded", body
    done = live.call(sign_in(), "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return dict(done["result"]), time.monotonic() - started


@pytest.mark.parametrize("tool", ["generate_video", "generate_video_from_image"])
@pytest.mark.parametrize(("seconds_long", "fps"), [(1, 16), (3, 16), (5, 24)])
def test_videos_from_the_real_model(
    real_settings: Settings,
    tokens: Tokens,
    identities: dict[str, Any],
    tool: str,
    seconds_long: int,
    fps: int,
    tmp_path: Path,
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

        def sign_in() -> str:
            return tokens.password("pel-test-runner", "analyst-a")

        arguments: dict[str, Any]
        if tool == "generate_video":
            arguments = {"prompt": "A synthetic red paper boat drifting on calm blue water, "
                         "soft daylight", "seed": 11}  # fmt: skip
        else:
            # As a person would: make a picture first, then bring it to life.
            picture, _ = make(live, sign_in, "generate_image", {
                "prompt": "a red lighthouse on a cliff at sunset, watercolor", "seed": 11})  # fmt: skip
            arguments = {"artifact_id": picture["artifact_id"], "aspect_ratio": "1:1",
                         "prompt": "The waves roll slowly against the cliff and the clouds drift "
                         "across the sky", "seed": 13}  # fmt: skip
        arguments |= {"resolution": "480p", "duration_seconds": seconds_long, "fps": fps}
        result, seconds = make(live, sign_in, tool, arguments)
        # Sign in again to fetch it, as a person would (viewer sessions are short-lived).
        viewer = Person(live, identities, "analyst-a")
        content = viewer.get(f"/api/artifacts/{result['artifact_id']}/content")
        assert content.status_code == 200
        assert content.headers["content-type"] == "video/mp4"
        info = check_mp4(content.content)
        (tmp_path / "clip.mp4").write_bytes(content.content)  # to look at by hand
        print(tmp_path / "clip.mp4")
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
