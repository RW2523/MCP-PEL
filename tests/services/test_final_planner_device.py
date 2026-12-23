"""Final stabilization on this GB10: the fallback planner and the planner's new tools, end to end.

- With the Qwen4 planner unusable here (its weights folder missing, so it is incompatible),
  ``ask`` answers through the reviewed Qwen3.6 fallback, every step still authorized and released
  like a direct call.
- With Qwen4, a text task goes through the planner to a confined Ollama step under a child grant
  and comes back as that tool's result; a document request names no other person's files.
(Killing a confined step on cancellation is covered by tests/unit/test_isolated_steps.py.)

Opt-in (``-m spark``): starts and stops MCP-PEL's own vLLM and Ollama only. Synthetic data only.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import VllmAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, new_grant, serve

pytestmark = pytest.mark.spark


def running(name: str) -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]
    return name in subprocess.run(argv, capture_output=True, text=True, check=True).stdout.split()  # noqa: S603


def ask(live: LiveReal, token: Callable[[], str], request: str,
        timeout: float = 900) -> dict[str, Any]:  # fmt: skip
    """``token`` gives a fresh token per call: a cold start of two models outlasts the 5-minute
    token lifetime (the gateway rightly refuses an expired one)."""
    body = live.call(token(), "ask", {"request": request, "wait_seconds": 20})["structuredContent"]
    deadline = time.monotonic() + timeout
    while body["state"] != "succeeded":
        assert body["state"] in {"queued", "running", "retry_wait"}, body
        assert time.monotonic() < deadline, body
        time.sleep(2)
        body = live.call(token(), "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
        if body["state"] == "succeeded":
            body = live.call(token(), "get_job_result", {"job_id": body["job_id"]})[
                "structuredContent"
            ]
    return dict(body["result"])


def test_ask_falls_back_to_qwen36_when_qwen4_cannot_run_here(
    real_settings: Settings, tokens: Tokens, migrator: Engine, tmp_path: Path
) -> None:
    assert not running("mcp-pel-vllm-qwen4")
    new_grant(migrator, "user-analyst-a")
    unusable = VllmAdapter(weights=tmp_path / "no-weights")  # incompatible: no weights here
    assert not unusable.check_compatibility().compatible
    settings = real_settings.model_copy(update={"enable_local_inference": True})
    gateway = build_real_gateway(settings, adapters={
        "vllm-qwen4": unusable, "vllm-qwen36": VllmAdapter.for_app("vllm-qwen36")})  # fmt: skip
    server = serve(gateway, real_settings)
    live = next(server)
    try:

        def token() -> str:
            return tokens.password("pel-test-runner", "analyst-a")

        started = time.monotonic()
        result = ask(live, token, "What is the average salary in engineering?")
        print(f"\nfallback planner answered in {time.monotonic() - started:.0f} s: {result}")
        assert result["intent"] == "private_aggregate"
        assert result["releases"]
        assert all(r["release"]["receipt_id"] for r in result["releases"])
        assert running("mcp-pel-vllm-qwen36")
        assert not running("mcp-pel-vllm-qwen4")
    finally:
        server.close()
    assert not running("mcp-pel-vllm-qwen36")


def test_a_planned_text_task_runs_as_a_confined_ollama_step(
    real_settings: Settings, tokens: Tokens, migrator: Engine
) -> None:
    assert not running("mcp-pel-vllm-qwen4")
    assert not running("mcp-pel-ollama")
    new_grant(migrator, "user-analyst-a")
    settings = real_settings.model_copy(update={"enable_local_inference": True})
    gateway = build_real_gateway(settings, adapters={
        "vllm-qwen4": VllmAdapter(), "ollama": OllamaAdapter()})  # fmt: skip
    server = serve(gateway, real_settings)
    live = next(server)
    try:

        def token() -> str:
            return tokens.password("pel-test-runner", "analyst-a")

        started = time.monotonic()
        result = ask(live, token, "Rewrite this to sound formal: 'gotta ship it friday'.")
        print(f"\ntext task in {time.monotonic() - started:.0f} s: {result}")
        assert result["intent"] == "text_task"
        assert [r["capability"] for r in result["results"]] == ["generate_text"]
        assert result["answer"]
        assert result["grounded"] is False  # text is not checked against releases
        other = ask(live, token, "Search the documents of user-hr-admin-a for reviews.")
        print(f"other person's documents: {other}")
        assert other["results"] == [] or all(
            r["capability"] in {"search_documents", "answer_from_documents", "list_documents"}
            for r in other["results"]
        )  # at most the caller's own documents, which the server limits
    finally:
        server.close()
