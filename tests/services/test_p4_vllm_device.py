"""P4.4 on this DGX Spark: the planner's vLLM container through the lifecycle, with eviction.

MCP-PEL's Ollama is started and left idle; then the planner is requested. Both cannot fit in the
memory budget, so the lifecycle stops the idle Ollama, starts the hardened vLLM container, checks
the served model's identity and runs one structured request. Opt-in: ``make spark-smoke``.
"""

from __future__ import annotations

import subprocess
import time
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine

from pel_core.adapters import AppState, LifecycleManager
from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.state_store import PostgresAppStateStore
from pel_core.adapters.vllm import VllmAdapter
from pel_core.clock import utc_now
from pel_core.jobs.grants import SignedGrant
from pel_core.resources import ResourceLedger, meminfo_mib

pytestmark = pytest.mark.spark
GRANT = SignedGrant(grant_id="xg-device", key_id="k", body_canonical="{}", signature="s")


def running() -> set[str]:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return {n for n in out.split() if n in {"mcp-pel-ollama", "mcp-pel-vllm-qwen4"}}


def test_the_planner_starts_hardened_and_evicts_an_idle_ollama(app_engine: Engine) -> None:
    assert running() == set(), "stop MCP-PEL's model containers first"
    lifecycle = LifecycleManager(
        {"ollama": OllamaAdapter(), "vllm-qwen4": VllmAdapter()},
        utc_now,
        ResourceLedger(app_engine, utc_now),
        PostgresAppStateStore(app_engine, utc_now),
    )
    try:
        lifecycle.release(lifecycle.ensure_ready("ollama", "device-test"))
        assert running() == {"mcp-pel-ollama"}
        before = meminfo_mib("MemAvailable")
        started = time.monotonic()
        lease = lifecycle.ensure_ready("vllm-qwen4", "device-test")
        ready_after = time.monotonic() - started
        assert lifecycle.state("ollama") is AppState.STOPPED  # evicted for memory
        assert running() == {"mcp-pel-vllm-qwen4"}
        held_gib = (before - meminfo_mib("MemAvailable")) / 1024
        result = (
            lifecycle.adapter("vllm-qwen4")
            .execute(
                "llm.structured",
                {
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "Classify the request. intent is 'aggregate' when it asks for a "
                                "statistic over a group of records (an average, total or count), "
                                "otherwise 'other'. Reply in JSON."
                            ),
                        },
                        {"role": "user", "content": "What is the average salary in engineering?"},
                    ],
                    "output_schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["intent"],
                        "properties": {
                            "intent": {"type": "string", "enum": ["aggregate", "other"]}
                        },
                    },
                    "schema_name": "device_probe",
                    "max_output_tokens": 64,
                },
                GRANT,
            )
            .output
        )
        lifecycle.release(lease)
        print(
            f"\nvLLM ready after {ready_after:.0f} s (incl. evicting Ollama); "
            f"about {held_gib:.1f} GiB held; structured call {result['latency_seconds']:.2f} s; "
            f"{datetime.now(UTC).isoformat(timespec='seconds')}; content {result['content']!r}"
        )
        assert result["content"] == {"intent": "aggregate"}
    finally:
        lifecycle.stop_all()
    assert running() == set()
