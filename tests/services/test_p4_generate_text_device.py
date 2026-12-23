"""P4.2 on this DGX Spark: generate_text end to end with the real Ollama container (in either
mode, E6: Docker, or a K3s pod with ``PEL_ORCHESTRATOR=k3s``).

Real Keycloak token -> gateway -> Cedar -> PostgreSQL job -> execution grant -> lifecycle lease
and memory reservation -> MCP-PEL's own Ollama on the GB10 -> typed result. The gateway's
shutdown stops the container. Opt-in: ``make spark-smoke``. Synthetic prompt only.
"""

from __future__ import annotations

import subprocess
import time

import pytest
from sqlalchemy import Engine, text

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.orchestration import app_profile
from pel_core.settings import Settings
from tests.services.conftest import Tokens, serve

pytestmark = pytest.mark.spark


def running() -> bool:
    """Ask the configured mode's own reviewed profile (Docker container or K3s pod, E6)."""
    argv = [str(app_profile("ollama")), "status"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return any(word in out.split() for word in ("Up", "Running"))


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


def test_a_new_gateway_stops_the_container_a_crashed_one_left(
    real_settings: Settings, app_engine: Engine
) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    crashed = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    assert crashed.lifecycle is not None
    crashed.lifecycle.release(crashed.lifecycle.ensure_ready("ollama", "device-test"))
    assert running()
    # The gateway process dies here: no close(), so nothing stops the container. Its database
    # sessions end with the process, which releases the one-controller lock.
    assert crashed.app_state is not None
    crashed.app_state.release_control()
    crashed.app_engine.dispose()
    crashed.query_engine.dispose()

    successor = build_real_gateway(real_settings, adapters={"ollama": OllamaAdapter()})
    try:
        assert not running()
        assert successor.lifecycle is not None
        with app_engine.connect() as db:
            state = db.execute(
                text("SELECT state, controller_id FROM pel.app_instances WHERE app_id = 'ollama'")
            ).one()
            reserved = db.execute(
                text(
                    "SELECT count(*) FROM pel.reservations WHERE holder_kind = 'app' "
                    "AND holder_id = 'ollama' AND released_at IS NULL"
                )
            ).scalar_one()
        assert tuple(state) == ("stopped", successor.lifecycle.controller_id)
        assert reserved == 0
    finally:
        successor.close()
