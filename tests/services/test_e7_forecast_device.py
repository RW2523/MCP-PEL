"""E7 on this DGX Spark (ADR-0026): estimates from the real model application, real job history and
the GPU's measured temperature. Opt-in: ``make spark-smoke``. Synthetic prompts only."""

from __future__ import annotations

import subprocess
import time
from typing import Any

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import Tokens, serve

pytestmark = pytest.mark.spark


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-ollama" in out.split()


def test_estimates_follow_the_real_model(real_settings: Settings, tokens: Tokens) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    gateway = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")

        def estimate() -> dict[str, Any]:
            return dict(live.call(token, "estimate_job_resources", {"tool": "generate_text"})[
                "structuredContent"])  # fmt: skip

        cold = estimate()
        print(f"\nbefore any job: {cold}")
        assert cold["application"] == "cold"
        assert cold["advice"] == "expect_cold_start"
        started = time.monotonic()
        for i in range(6):
            body = live.call(token, "generate_text", {
                "prompt": f"Name a colour. ({i})", "max_tokens": 16, "wait_seconds": 20})[
                "structuredContent"]  # fmt: skip
            deadline = time.monotonic() + 600
            while body["state"] not in {"succeeded", "failed"}:
                assert time.monotonic() < deadline, body
                time.sleep(1)
                body = live.call(token, "get_job_status", {"job_id": body["job_id"]})[
                    "structuredContent"
                ]
            assert body["state"] == "succeeded", body
        warm = estimate()
        print(f"after 6 jobs ({time.monotonic() - started:.0f} s): {warm}")
        assert warm["application"] == "ready"
        assert warm["advice"] in {"run_now", "expect_wait"}
        assert isinstance(warm["typical_run_seconds"], int)
        assert warm["gpu_hot"] in {True, False}  # the GB10 reports its temperature
    finally:
        server.close()
