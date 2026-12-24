"""F2 inference backends over HTTP (ADR-0034): Keycloak tokens, Cedar, PostgreSQL jobs and the
lifecycle, with scripted Ollama and TensorRT-LLM servers. Who sees which backend, who may run the
suites, and that generate_text's speed preference runs where the measurements say."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine

from pel_core.adapters.base import ApplicationAdapter
from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST as OLLAMA_MANIFEST
from pel_core.adapters.ollama import OllamaAdapter, load_lock
from pel_core.adapters.trtllm import MANIFEST as TRT_MANIFEST
from pel_core.adapters.trtllm import SERVED, TrtllmAdapter
from pel_core.cli import set_role
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, new_grant, serve

pytestmark = pytest.mark.services
LONG = "Log line: sensor 3 reported value 120. " * 400  # 15,600 characters (the cap is 16,000)
DEVELOPER = "user-analyst-a"


def small(path: Path) -> Any:
    manifest = load_manifest(path)
    resources = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    return manifest.model_copy(update={"resources": resources})


class Ollama:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in load_lock().items()]
            return httpx2.Response(200, json={"models": models})
        body = json.loads(request.content)
        self.prompts.append(body["messages"][0]["content"])
        lines = [{"message": {"content": "from ollama"}, "done": False},
                 {"message": {"content": ""}, "done": True, "eval_count": 2}]  # fmt: skip
        return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


class Trt:
    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/health":
            return httpx2.Response(200)
        if request.url.path == "/v1/models":
            return httpx2.Response(200, json={"data": [{"id": SERVED}]})
        body = json.loads(request.content)
        self.bodies.append(body)
        if body.get("stream"):
            events = [{"choices": [{"delta": {"content": "4"}}]},
                      {"choices": [], "usage": {"completion_tokens": 1}}]  # fmt: skip
            lines = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
            return httpx2.Response(200, content=lines.encode())
        content = json.dumps({"city": "Tokyo", "country": "Japan"})
        return httpx2.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.fixture
def servers() -> tuple[Ollama, Trt]:
    return Ollama(), Trt()


@pytest.fixture
def live(
    real_settings: Settings, servers: tuple[Ollama, Trt], tmp_path: Path
) -> Iterator[LiveReal]:
    ollama, trt = servers
    weights = tmp_path / "weights"
    weights.mkdir()
    (weights / "config.json").write_text("{}")
    profile = tmp_path / "trt.sh"  # a stand-in start; the real hash check needs its list beside it
    profile.write_text("#!/bin/sh\nexit 0\n")
    profile.chmod(0o700)
    (tmp_path / "trt.config.sha256").write_text("")
    adapters: dict[str, ApplicationAdapter] = {
        "ollama": OllamaAdapter(lock=load_lock(), transport=httpx2.MockTransport(ollama),
                                profile=Path("/bin/true"), manifest=small(OLLAMA_MANIFEST)),
        "trtllm-qwen3-8b": TrtllmAdapter(transport=httpx2.MockTransport(trt),
                                         profile=profile, weights=weights,
                                         manifest=small(TRT_MANIFEST)),
    }  # fmt: skip
    yield from serve(build_real_gateway(real_settings, adapters=adapters), real_settings)


def tool(live: LiveReal, token: str, name: str, arguments: Any = None) -> dict[str, Any]:
    result = live.call(token, name, arguments or {})
    assert not result.get("isError"), result
    return dict(result["structuredContent"])


def finished(live: LiveReal, token: str, job: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 60
    while job["state"] not in ("succeeded", "failed", "canceled", "timed_out"):
        assert time.monotonic() < deadline, job
        time.sleep(0.2)
        job = tool(live, token, "get_job_status", {"job_id": job["job_id"]})
    assert job["state"] == "succeeded", job
    return dict(tool(live, token, "get_job_result", {"job_id": job["job_id"]})["result"])


def listed(live: LiveReal, token: str) -> set[str]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    return {t["name"] for t in live.post(body, token).json()["result"]["tools"]}


def test_an_employee_sees_the_backends_behind_their_tools_but_not_the_suites(
    live: LiveReal, tokens: Tokens
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    names = listed(live, token)
    assert {"list_inference_backends", "compare_inference_backends"} <= names
    assert not {"benchmark_model", "evaluate_model"} & names
    backends = tool(live, token, "list_inference_backends")["backends"]
    by_id = {b["id"]: b for b in backends}
    assert set(by_id) == {"ollama-qwen4", "trtllm-qwen3-8b"}  # only what is installed
    assert by_id["trtllm-qwen3-8b"]["engine"] == "tensorrt-llm"
    assert by_id["trtllm-qwen3-8b"]["used_by"] == ["generate_text"]
    assert by_id["trtllm-qwen3-8b"]["state"] == "cold"
    compared = tool(live, token, "compare_inference_backends")
    assert compared["measured_on"] == "2026-12-24"
    rows = {r["id"]: r for r in compared["backends"]}
    assert rows["trtllm-qwen3-8b"]["metrics"]["memory_gib"] == 19.1
    assert compared["speed_choice"] == "ollama-qwen4"  # faster decoding wins a short prompt
    refused = live.call(token, "benchmark_model", {"backend": "trtllm-qwen3-8b"})
    assert refused.get("isError")


def test_an_unenrolled_device_sees_no_backend(live: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-unenrolled", "analyst-a")
    assert "list_inference_backends" not in listed(live, token)


def test_speed_runs_where_the_measurements_say_and_quality_never_moves(
    live: LiveReal, tokens: Tokens, servers: tuple[Ollama, Trt]
) -> None:
    ollama, trt = servers
    token = tokens.password("pel-test-runner", "employee-a")

    def text(prompt: str, tokens: int, **extra: Any) -> dict[str, Any]:
        arguments = {"prompt": prompt, "max_tokens": tokens, "wait_seconds": 10, **extra}
        return finished(live, token, tool(live, token, "generate_text", arguments))

    # Both cold: a long prompt with a short answer reaches its first token sooner on TensorRT-LLM.
    result = text(LONG, 16, preference="speed")
    assert (result["backend"], result["model"], result["text"]) == (
        "trtllm-qwen3-8b", "qwen3-8b-fp8", "4",
    )  # fmt: skip
    assert trt.bodies[-1]["chat_template_kwargs"] == {"enable_thinking": False}
    # Quality never moves, whatever is running.
    assert text(LONG, 16)["backend"] == "ollama-qwen4"
    # Both ready: a short prompt decodes faster on Qwen4.
    assert text("Hello", 64, preference="speed")["backend"] == "ollama-qwen4"
    assert len(trt.bodies) == 1  # only the first request reached TensorRT-LLM
    assert ollama.prompts == [LONG, "Hello"]


@pytest.fixture
def developer(migrator: Engine) -> Iterator[str]:
    set_role(migrator, DEVELOPER, "developer", add=True)
    yield DEVELOPER
    set_role(migrator, DEVELOPER, "developer", add=False)


def test_a_developer_runs_the_quality_suite_and_gets_numbers_only(
    developer: str, live: LiveReal, tokens: Tokens, migrator: Engine, servers: tuple[Ollama, Trt]
) -> None:
    _, trt = servers
    new_grant(migrator, developer)
    token = tokens.password("pel-test-runner", "analyst-a")
    assert {"benchmark_model", "evaluate_model"} <= listed(live, token)
    job = tool(live, token, "evaluate_model", {"backend": "trtllm-qwen3-8b", "wait_seconds": 10})
    result = finished(live, token, job)
    assert set(result) == {"backend", "engine", "model", "suite", "metrics"}
    assert result["suite"] == "pel-inference-suite-v1"
    assert set(result["metrics"]) == {"quality_score", "structured_valid_rate"}
    assert result["metrics"]["structured_valid_rate"] == pytest.approx(1 / 3, abs=0.01)
    assert len(trt.bodies) == 15  # 12 questions and 3 JSON-schema answers, fixed by the server
    refused = live.call(token, "evaluate_model", {"backend": "vllm-qwen4"})
    assert refused.get("isError")
