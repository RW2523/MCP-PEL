"""P5.4 on this DGX Spark: one private image generated with the real ComfyUI and DreamShaper 8,
readable by its owner only (the P5 exit gate). Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.media import sanitize_png
from pel_core.resources import meminfo_mib
from pel_core.settings import Settings
from tests.services.conftest import Tokens, serve
from tests.services.test_p3_artifacts import who

pytestmark = pytest.mark.spark


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-comfyui" in out.split()


def test_one_private_image_on_the_gpu(
    real_settings: Settings, tokens: Tokens, tmp_path: Path
) -> None:
    assert not running(), "stop mcp-pel-comfyui first; this test owns its lifecycle"
    gateway = build_real_gateway(real_settings, adapters={"comfyui": ComfyUIAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    before = meminfo_mib("MemAvailable")
    try:
        owner = tokens.password("pel-test-runner", "analyst-a")
        started = time.monotonic()
        body = live.call(
            owner,
            "generate_image",
            {"prompt": "a red lighthouse on a cliff at sunset, watercolor", "seed": 11},
        )["structuredContent"]
        deadline = time.monotonic() + 400
        while body["state"] != "succeeded":
            assert body["state"] in {"queued", "running", "retry_wait"}, body
            assert time.monotonic() < deadline
            time.sleep(1)
            body = live.call(owner, "get_job_status", {"job_id": body["job_id"]})[
                "structuredContent"
            ]
            if body["state"] == "succeeded":
                body = live.call(owner, "get_job_result", {"job_id": body["job_id"]})[
                    "structuredContent"
                ]
        held = (before - meminfo_mib("MemAvailable")) / 1024
        result = body["result"]
        print(
            f"\nimage in {time.monotonic() - started:.0f} s incl. start; about {held:.1f} GiB held; {result}"
        )
        assert gateway.artifacts is not None
        data = gateway.artifacts.read(who(), result["artifact_id"])  # the owner can read it
        assert data is not None
        (tmp_path / "image.png").write_bytes(data)  # to look at by hand
        print(tmp_path / "image.png")
        _, info = sanitize_png(data)
        assert (info.width, info.height, info.dropped_chunks) == (512, 512, 0)
        assert gateway.artifacts.read(who("user-employee-a"), result["artifact_id"]) is None
        other = tokens.password("pel-test-runner-b", "analyst-b")
        listed = live.call(other, "list_artifacts", {})["structuredContent"]["artifacts"]
        assert result["artifact_id"] not in {a["artifact_id"] for a in listed}
    finally:
        server.close()
    assert not running()
