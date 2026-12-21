"""P4.2 on this DGX Spark: generate_text end to end with the real Ollama container.

Real Keycloak token -> gateway -> Cedar -> PostgreSQL job -> execution grant -> lifecycle lease
and memory reservation -> MCP-PEL's own Ollama on the GB10 -> typed result. The gateway's
shutdown stops the container. Opt-in: ``make spark-smoke``. Synthetic prompt only.
"""

from __future__ import annotations

import subprocess
import time

import pytest

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import Tokens, serve

pytestmark = pytest.mark.spark


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    names = subprocess.run(argv, capture_output=True, text=True, check=True).stdout.split()  # noqa: S603
    return "mcp-pel-ollama" in names


def test_generate_text_on_the_gpu_through_the_gateway(
    real_settings: Settings, tokens: Tokens
) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    gateway = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        started = time.monotonic()
        out = live.call(
            token,
            "generate_text",
            {"prompt": "What is 12 times 17? Reply with the number only.", "max_tokens": 32},
        )
        assert out.get("isError") is not True, out
        job_id = out["structuredContent"]["job_id"]
        deadline = time.monotonic() + 300
        while True:
            result = live.call(token, "get_job_result", {"job_id": job_id})
            if not result.get("isError"):
                break
            assert time.monotonic() < deadline, result
            time.sleep(1)
        cold = time.monotonic() - started
        body = result["structuredContent"]["result"]
        assert "204" in body["text"]
        assert body["model"] == "qwen4-35b-a3b"
        started = time.monotonic()
        warm = live.call(token, "generate_text", {"prompt": "Say OK.", "max_tokens": 8})
        assert warm["structuredContent"]["state"] == "succeeded"
        print(f"\ncold call {cold:.1f} s, warm call {time.monotonic() - started:.1f} s")
        assert gateway.lifecycle is not None
        assert gateway.lifecycle.starts("ollama") == 1
        assert running()
    finally:
        server.close()
    assert not running()
