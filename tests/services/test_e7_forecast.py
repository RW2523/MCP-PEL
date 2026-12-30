"""E7 resource-aware planning over HTTP (ADR-0026): real tokens, Cedar, the job system, the pool
file and the lifecycle; Ollama is a fake that can be made to fail.

The estimate is measured (history from real job events), coarse, and only advice: admission still
decides every job, and a workflow takes its reviewed fallback when a model cannot run now.
"""

from __future__ import annotations

import base64
import json
import time
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest

from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.clock import utc_now
from pel_core.db.engine import make_engine
from pel_core.forecast import Forecast
from pel_core.gateway.app import build_real_gateway
from pel_core.media import PPTX
from pel_core.settings import Settings
from tests.pptxtools import deck
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p5_vision import LOCK

pytestmark = pytest.mark.services
TEXT = {"prompt": "Say hello.", "max_tokens": 8, "wait_seconds": 20}


class Ollama:
    def __init__(self) -> None:
        self.down = False
        self.chats = 0
        self.delay = 0.0

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if self.down:
            return httpx2.Response(503)
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in LOCK.items()]
            return httpx2.Response(200, json={"models": models})
        self.chats += 1
        time.sleep(self.delay)
        lines = [{"message": {"content": "Hello."}, "done": False},
                 {"message": {"content": ""}, "done": True, "eval_count": 2}]  # fmt: skip
        return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())


def gateway(settings: Settings, ollama: Ollama, memory_gib: float = 1.0) -> Any:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(
        update={"memory_gib": memory_gib, "peak_memory_gib": memory_gib}
    )
    adapter = OllamaAdapter(
        lock=LOCK, transport=httpx2.MockTransport(ollama), profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )  # fmt: skip
    return build_real_gateway(settings, adapters={"ollama": adapter})


@pytest.fixture
def ollama() -> Ollama:
    return Ollama()


@pytest.fixture
def live(real_settings: Settings, ollama: Ollama) -> Iterator[LiveReal]:
    yield from serve(gateway(real_settings, ollama), real_settings)


def estimate(live: LiveReal, token: str, tool: str) -> dict[str, Any]:
    return dict(live.call(token, "estimate_job_resources", {"tool": tool})["structuredContent"])


def finish(live: LiveReal, token: str, body: dict[str, Any]) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while body.get("state") not in {"succeeded", "failed", "canceled"}:
        assert time.monotonic() < deadline, body
        time.sleep(0.1)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    if body["state"] == "succeeded" and "result" not in body:
        body = live.call(token, "get_job_result", {"job_id": body["job_id"]})["structuredContent"]
    return body


def test_the_estimate_follows_the_model_and_measured_history(
    live: LiveReal, tokens: Tokens, real_settings: Settings
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    first = estimate(live, token, "generate_text")
    assert first["tool"] == "generate_text"
    assert first["application"] in {"cold", "ready"}
    for _ in range(6):  # history from real job events, at least 5 samples
        assert (
            finish(live, token, live.call(token, "generate_text", TEXT)["structuredContent"])[
                "state"
            ]
            == "succeeded"
        )
    warm = estimate(live, token, "generate_text")
    assert warm["application"] == "ready"
    assert warm["advice"] in {"run_now", "expect_wait"}
    # Test clients' jobs are measured only when asked for: they must not set what people see.
    ctx_engine = make_engine(real_settings, "migrator")
    everyone = Forecast(ctx_engine, utc_now, ignore_clients=frozenset()).history("generate_text")
    people = Forecast(ctx_engine, utc_now).history("generate_text")
    ctx_engine.dispose()
    assert everyone is not None
    assert everyone.samples >= 6 + (people.samples if people else 0)
    assert (warm["typical_run_seconds"] is None) == (people is None)
    assert warm["pool_load"] in {"idle", "busy"}
    assert warm["gpu_hot"] in {True, False, None}  # measured or unavailable, never invented
    # Nothing about any person, request or result is in it.
    text = json.dumps(warm)
    assert "Say hello" not in text
    assert "user-" not in text


def test_only_tools_the_person_may_run_can_be_asked_about(live: LiveReal, tokens: Tokens) -> None:
    agent = tokens.agent()  # an external agent holds no data role
    refused = live.call(agent, "estimate_job_resources", {"tool": "generate_text"})
    assert refused["structuredContent"]["code"] == "POLICY_DENIED"
    analyst = tokens.password("pel-test-runner", "analyst-a")
    unknown = live.call(analyst, "estimate_job_resources", {"tool": "apply_code_change"})
    assert unknown["structuredContent"]["code"] == "POLICY_DENIED"  # looks like no tool at all


def test_a_workflow_skips_to_its_fallback_when_the_model_cannot_run(
    real_settings: Settings, tokens: Tokens, ollama: Ollama
) -> None:
    # A model that needs far more memory than this Spark has: it can never start here.
    server = serve(gateway(real_settings, ollama, memory_gib=4096.0), real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        assert estimate(live, token, "generate_text")["advice"] == "unavailable"
        assert estimate(live, token, "generate_text")["application_reason"] == (
            "insufficient_resources"
        )
        stored = live.call(token, "store_artifact", {
            "media_type": PPTX,
            "content_base64": base64.b64encode(deck([("Plan", "Ship it", "")])).decode(),
        })["structuredContent"]["artifact_id"]  # fmt: skip
        inputs = {"deck": stored, "audience": "general", "focus": "clarity"}
        started = time.monotonic()
        body = finish(live, token, live.call(token, "run_workflow", {
            "workflow": "review_presentation_v1", "inputs": inputs, "wait_seconds": 20,
        })["structuredContent"])  # fmt: skip
        assert body["state"] == "succeeded", body
        assert time.monotonic() - started < 15  # no waiting for a model that cannot run
        assert body["result"]["outputs"]["review"].startswith("The review could not be written.")
        outcomes: dict[str, str] = {}
        for entry in body["result"]["lineage"]:  # a node's own entry comes before its fallback's
            outcomes.setdefault(entry["node"], entry["outcome"])
        assert outcomes["look"] == "resource_fallback"
        assert outcomes["review"] == "resource_fallback"
        assert ollama.chats == 0
    finally:
        server.close()


def test_a_full_pool_is_forecast_and_admission_still_refuses(
    real_settings: Settings, tokens: Tokens, ollama: Ollama, tmp_path: Path
) -> None:
    text = Path(real_settings.pool_file).read_text()
    pools = tomllib.loads(text)
    # The llm pool runs one job and holds at most two unfinished ones (running or queued).
    start = text.index("[pools.llm]")
    end = text.index("[", start + 1)
    text = (
        text[:start] + "[pools.llm]\nworkers = 1\nmax_running = 1\nmax_queued = 2\n\n" + text[end:]
    )
    assert pools["pools"]["llm"]
    small = tmp_path / "worker_pools_v1.toml"  # the id must match the file name
    small.write_text(text)
    settings = real_settings.model_copy(update={"pool_file": small})
    server = serve(gateway(settings, ollama), real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        ollama.delay = 6.0  # the running job holds the pool's one slot
        running = live.call(token, "generate_text", {**TEXT, "wait_seconds": 0})
        deadline = time.monotonic() + 15
        while live.call(token, "get_job_status", {"job_id": running["structuredContent"][
                "job_id"]})["structuredContent"]["state"] != "running":  # fmt: skip
            assert time.monotonic() < deadline
            time.sleep(0.1)
        second = {**TEXT, "prompt": "Say goodbye.", "wait_seconds": 0}  # identical requests dedupe
        queued = live.call(token, "generate_text", second)["structuredContent"]
        assert queued["state"] == "queued"
        full = estimate(live, token, "generate_text")
        assert (full["pool_load"], full["advice"], full["expected_wait"]) == (
            "full", "try_later", "refused_until_room"
        )  # fmt: skip
        # The forecast is advice only: admission refuses the next job on its own.
        refused = live.call(token, "generate_text", {**TEXT, "prompt": "Say thanks.",
                                                     "wait_seconds": 0})  # fmt: skip
        assert refused["structuredContent"]["code"] == "RESOURCE_QUEUED"
        live.call(token, "cancel_job", {"job_id": queued["job_id"]})
    finally:
        server.close()


def test_a_job_says_that_its_model_is_starting(
    real_settings: Settings, tokens: Tokens, ollama: Ollama
) -> None:
    """Mac check, 2026-12-30: a cold model looked like a stuck job, and the host gave up."""
    ollama.down = True  # started, but not answering yet: what a loading model looks like
    server = serve(gateway(real_settings, ollama), real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        # The start call itself says so when its wait ends, and so does each later look.
        ask = {**TEXT, "prompt": "Say good morning.", "wait_seconds": 2}  # identical ones dedupe
        body = live.call(token, "generate_text", ask)["structuredContent"]
        assert (body["state"], body.get("waiting_for")) == ("running", "model_start")
        job = {"job_id": body["job_id"]}
        seen = live.call(token, "get_job_status", job)["structuredContent"]
        assert seen["waiting_for"] == "model_start"
        ollama.down = False
        assert finish(live, token, seen)["state"] == "succeeded"
        done = live.call(token, "get_job_status", job)["structuredContent"]
        assert done["state"] == "succeeded"
        assert "waiting_for" not in done
    finally:
        server.close()
