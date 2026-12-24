"""F2 on this DGX Spark (ADR-0034): TensorRT-LLM serving Qwen3-8B-FP8 behind the gateway, in
MCP-PEL's own hardened container, every call in a confined step. generate_text's speed preference
picks it for a long prompt with a short answer; a developer runs the fixed quality and speed
suites on it. Opt-in: ``make spark-smoke``. It starts and stops MCP-PEL's own TensorRT-LLM only
(Ollama is registered but not started: quality is never asked for here).
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.adapters.base import ApplicationAdapter
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.trtllm import TrtllmAdapter
from pel_core.cli import set_role
from pel_core.gateway.app import build_real_gateway
from pel_core.sandbox.isolated_adapter import IsolatedAdapter
from pel_core.settings import Settings
from tests.services.conftest import Tokens, new_grant, serve

pytestmark = pytest.mark.spark
NAME = "mcp-pel-trtllm-qwen3-8b"
DEVELOPER = "user-analyst-a"
LONG = "".join(
    f"Log line {i}: sensor {i % 17} reported value {i * 37 % 1000}. " for i in range(300)
)


def running(name: str) -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return name in out.split()


def finish(live: Any, token: str, body: dict[str, Any], seconds: float = 900) -> dict[str, Any]:
    deadline = time.monotonic() + seconds
    while body["state"] not in {"succeeded", "failed"}:
        assert time.monotonic() < deadline, body
        time.sleep(1)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    assert body["state"] == "succeeded", body
    return dict(live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"])


@pytest.fixture
def developer(migrator: Engine) -> Iterator[str]:
    set_role(migrator, DEVELOPER, "developer", add=True)
    yield DEVELOPER
    set_role(migrator, DEVELOPER, "developer", add=False)


def test_tensorrt_llm_behind_the_gateway_on_the_gpu(
    real_settings: Settings, tokens: Tokens, migrator: Engine, developer: str
) -> None:
    assert not running(NAME), "stop mcp-pel-trtllm-qwen3-8b first; this test owns its lifecycle"
    adapters: dict[str, ApplicationAdapter] = {
        "ollama": OllamaAdapter(),
        "trtllm-qwen3-8b": TrtllmAdapter(),
    }
    gateway = build_real_gateway(real_settings, adapters=adapters)
    assert gateway.lifecycle is not None
    assert isinstance(gateway.lifecycle.adapter("trtllm-qwen3-8b"), IsolatedAdapter)
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        employee = tokens.password("pel-test-runner", "employee-a")
        started = time.monotonic()
        body = live.call(employee, "generate_text", {
            "prompt": LONG + "\nWhich sensor number appears in log line 299? Number only.",
            "max_tokens": 8, "preference": "speed", "wait_seconds": 0,
        })["structuredContent"]  # fmt: skip
        result = finish(live, employee, body)["result"]
        print(
            f"\nspeed, long prompt ({time.monotonic() - started:.0f} s incl. cold start): {result}"
        )
        assert (result["backend"], result["model"]) == ("trtllm-qwen3-8b", "qwen3-8b-fp8")
        # The answer's correctness is the quality suite's to measure (7 of 12 exact answers for
        # this 8B model); here: a short answer from the real server, through a confined step.
        assert result["text"].strip().strip(".").isdigit()
        assert running(NAME)

        new_grant(migrator, developer)
        dev = tokens.password("pel-test-runner", "analyst-a")
        started = time.monotonic()
        body = live.call(dev, "evaluate_model",
                         {"backend": "trtllm-qwen3-8b"})["structuredContent"]  # fmt: skip
        quality = finish(live, dev, body)["result"]
        print(f"evaluate ({time.monotonic() - started:.0f} s): {quality['metrics']}")
        assert quality["metrics"]["structured_valid_rate"] == 1.0
        assert quality["metrics"]["quality_score"] >= 0.5

        started = time.monotonic()
        body = live.call(dev, "benchmark_model",
                         {"backend": "trtllm-qwen3-8b"})["structuredContent"]  # fmt: skip
        speed = finish(live, dev, body)["result"]
        print(f"benchmark through confined steps ({time.monotonic() - started:.0f} s): "
              f"{speed['metrics']}")  # fmt: skip
        assert speed["metrics"]["tokens_per_second"] > 10
        assert speed["metrics"]["first_token_seconds"] < 1.0
        listed = live.call(employee, "list_inference_backends", {})["structuredContent"]
        states = {b["id"]: b["state"] for b in listed["backends"]}
        assert states == {"ollama-qwen4": "cold", "trtllm-qwen3-8b": "ready"}
    finally:
        server.close()
    deadline = time.monotonic() + 120
    while running(NAME):
        assert time.monotonic() < deadline, "TensorRT-LLM still running after the gateway closed"
        time.sleep(2)
