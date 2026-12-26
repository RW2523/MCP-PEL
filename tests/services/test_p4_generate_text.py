"""P4.2: generate_text over real HTTP with real Keycloak tokens, PostgreSQL jobs, grants,
lifecycle and reservations. Ollama itself is a fake (an in-process transport), so this runs
without the GPU; ``make spark-smoke`` covers the real container."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text

from pel_core.adapters import AppState
from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.ollama import MANIFEST, OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve

pytestmark = pytest.mark.services


def _uncached(settings: Settings) -> Settings:
    """These tests change the fake model's answers between tests without changing any model
    file, so the execution cache (ADR-0041) would hand one test another test's answer. Off
    here; the cache has its own tests (tests/services/test_d1_execution_cache.py)."""
    return settings.model_copy(update={"execution_cache": False})


PROMPT = "Synthetic prompt QZX-PLUM: what is 12 times 17?"
LOCK = {
    "qwen4:35b-a3b": {"manifest_sha256": "a" * 64, "layers": {"model": "sha256:1"}},
    "nomic-embed-text:latest": {"manifest_sha256": "b" * 64, "layers": {"model": "sha256:2"}},
}


class FakeOllama:
    """Answers like Ollama 0.40 (streamed NDJSON). ``hold`` keeps a chat open until released."""

    def __init__(self) -> None:
        self.chats: list[dict[str, Any]] = []
        self.hold = threading.Event()
        self.hold.set()

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/api/version":
            return httpx2.Response(200, json={"version": "0.40.25"})
        if request.url.path == "/api/tags":
            models = [{"name": n, "digest": e["manifest_sha256"]} for n, e in LOCK.items()]
            return httpx2.Response(200, json={"models": models})
        if request.url.path == "/api/chat":
            self.chats.append(json.loads(request.content))
            self.hold.wait(timeout=20)
            lines = [{"message": {"content": c}, "done": False} for c in ("12 x 17 = ", "204")]
            lines.append({"message": {"content": ""}, "done": True, "eval_count": 9})
            return httpx2.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
        return httpx2.Response(404)


@pytest.fixture
def fake() -> FakeOllama:
    return FakeOllama()


@pytest.fixture
def live_inference(real_settings: Settings, fake: FakeOllama) -> Iterator[LiveReal]:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK,
        transport=httpx2.MockTransport(fake),
        profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )
    yield from serve(
        build_real_gateway(_uncached(real_settings), adapters={"ollama": adapter}), real_settings
    )


def names(live: LiveReal, token: str) -> list[str]:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return [t["name"] for t in live.post(body, token).json()["result"]["tools"]]


def test_listed_only_when_enabled_and_permitted(live_inference: LiveReal, tokens: Tokens) -> None:
    assert "generate_text" in names(live_inference, tokens.password("pel-test-runner", "analyst-a"))
    assert "generate_text" not in names(live_inference, tokens.agent())
    assert "generate_text" not in names(
        live_inference, tokens.password("pel-unenrolled", "analyst-a")
    )


def test_not_offered_when_inference_is_off(live_real: LiveReal, tokens: Tokens) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    assert "generate_text" not in names(live_real, token)
    result = live_real.call(token, "generate_text", {"prompt": "hi"})
    assert result["isError"] is True


def test_generates_with_the_fixed_model_and_returns_only_declared_fields(
    live_inference: LiveReal, tokens: Tokens, fake: FakeOllama
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    out = live_inference.call(token, "generate_text", {"prompt": PROMPT, "max_tokens": 64})
    assert out.get("isError") is not True, out
    body = out["structuredContent"]
    assert body["state"] == "succeeded"
    assert body["result"] == {
        "text": "12 x 17 = 204",
        "model": "qwen4-35b-a3b",
        "completion_tokens": 9,
        "backend": "ollama-qwen4",  # F2 (ADR-0034): the default, quality
    }
    assert set(body) == {"job_id", "state", "attempts", "result"}
    sent = fake.chats[-1]
    assert sent["model"] == "qwen4:35b-a3b"
    assert sent["think"] is False
    assert sent["messages"] == [{"role": "user", "content": PROMPT}]
    assert sent["options"]["num_predict"] == 64


@pytest.mark.parametrize(
    "arguments",
    [
        {"prompt": "x", "model": "llama3.1:latest"},
        {"prompt": "x", "max_tokens": 100_000},
        {"prompt": ""},
        {"prompt": "x" * 16_001},
        {"prompt": "x", "wait_seconds": 600},
        {"prompt": "x", "think": True},
    ],
)
def test_callers_cannot_choose_the_model_or_exceed_bounds(
    live_inference: LiveReal, tokens: Tokens, fake: FakeOllama, arguments: dict[str, Any]
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    assert live_inference.call(token, "generate_text", arguments)["isError"] is True
    assert fake.chats == []


def test_poll_then_fetch_and_only_the_owner_can_read(
    live_inference: LiveReal, tokens: Tokens, fake: FakeOllama
) -> None:
    owner = tokens.password("pel-test-runner", "analyst-a")
    other = tokens.password("pel-test-runner", "employee-a")
    fake.hold.clear()
    started = live_inference.call(owner, "generate_text", {"prompt": PROMPT, "wait_seconds": 0})
    job_id = started["structuredContent"]["job_id"]
    assert started["structuredContent"]["state"] in {"queued", "running"}
    fake.hold.set()
    deadline = time.monotonic() + 20
    while True:
        result = live_inference.call(owner, "get_job_result", {"job_id": job_id})
        if not result.get("isError"):
            break
        assert time.monotonic() < deadline, result
        time.sleep(0.1)
    assert result["structuredContent"]["result"]["text"] == "12 x 17 = 204"
    for tool in ("get_job_result", "get_job_status", "cancel_job"):
        denied = live_inference.call(other, tool, {"job_id": job_id})
        assert denied["isError"] is True


def test_cancel_while_generating(
    live_inference: LiveReal, tokens: Tokens, fake: FakeOllama
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    fake.hold.clear()
    job_id = live_inference.call(token, "generate_text", {"prompt": PROMPT, "wait_seconds": 0})[
        "structuredContent"
    ]["job_id"]
    deadline = time.monotonic() + 10
    while not fake.chats:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    live_inference.call(token, "cancel_job", {"job_id": job_id})
    time.sleep(2.5)  # the worker's heartbeat (every second) picks up the request
    fake.hold.set()
    deadline = time.monotonic() + 20
    while True:
        state = live_inference.call(token, "get_job_status", {"job_id": job_id})[
            "structuredContent"
        ]["state"]
        if state in {"canceled", "succeeded", "failed"}:
            break
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert state == "canceled"


def test_one_start_reserved_memory_released_on_close_and_prompt_kept_out_of_audit(
    real_settings: Settings, fake: FakeOllama, tokens: Tokens, app_engine: Engine
) -> None:
    manifest = load_manifest(MANIFEST)
    small = manifest.resources.model_copy(update={"memory_gib": 1.0, "peak_memory_gib": 1.0})
    adapter = OllamaAdapter(
        lock=LOCK,
        transport=httpx2.MockTransport(fake),
        profile=Path("/bin/true"),
        manifest=manifest.model_copy(update={"resources": small}),
    )
    gateway = build_real_gateway(_uncached(real_settings), adapters={"ollama": adapter})
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        for _ in range(2):
            out = live.call(token, "generate_text", {"prompt": PROMPT})
            assert out["structuredContent"]["state"] == "succeeded"
        assert gateway.lifecycle is not None
        assert gateway.lifecycle.starts("ollama") == 1
        assert gateway.lifecycle.state("ollama") is AppState.READY
        assert gateway.lifecycle.active_leases("ollama") == 0
        with app_engine.connect() as db:
            held = db.execute(
                text(
                    "SELECT count(*) FROM pel.reservations WHERE holder_kind = 'app' "
                    "AND holder_id = 'ollama' AND released_at IS NULL"
                )
            ).scalar_one()
            in_audit = db.execute(
                text("SELECT count(*) FROM pel.audit_events WHERE body_canonical LIKE :p"),
                {"p": "%QZX-PLUM%"},
            ).scalar_one()
        assert held == 1
        assert in_audit == 0
    finally:
        server.close()
    assert gateway.lifecycle.state("ollama") is AppState.STOPPED
    with app_engine.connect() as db:
        still = db.execute(
            text(
                "SELECT count(*) FROM pel.reservations WHERE holder_kind = 'app' "
                "AND holder_id = 'ollama' AND released_at IS NULL"
            )
        ).scalar_one()
    assert still == 0


def test_long_prompts_up_to_the_advertised_limit_are_accepted(
    live_inference: LiveReal, tokens: Tokens, fake: FakeOllama
) -> None:
    """Audit fix: a general 2 KB argument cap used to reject prompts far below 16,000."""
    token = tokens.password("pel-test-runner", "analyst-a")
    for prompt in ("a" * 16_000, "\u00e9\u4e2d" * 8_000):
        out = live_inference.call(token, "generate_text", {"prompt": prompt})
        assert out.get("isError") is not True, out
        assert fake.chats[-1]["messages"][0]["content"] == prompt


def test_revoking_the_grant_stops_a_generation_in_flight(
    live_inference: LiveReal,
    tokens: Tokens,
    fake: FakeOllama,
    migrator: Engine,
    app_engine: Engine,
) -> None:
    from pel_core.cli import revoke_grant
    from tests.services.conftest import new_grant

    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    try:
        fake.hold.clear()
        job_id = live_inference.call(token, "generate_text", {"prompt": PROMPT, "wait_seconds": 0})[
            "structuredContent"
        ]["job_id"]
        deadline = time.monotonic() + 10
        while not fake.chats:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert revoke_grant(migrator, grant)
        time.sleep(7)  # the worker re-checks authorization every 5 s
        fake.hold.set()
        deadline = time.monotonic() + 20
        while True:
            state = live_inference.call(token, "get_job_status", {"job_id": job_id})[
                "structuredContent"
            ]["state"]
            if state in {"failed", "succeeded", "canceled"}:
                break
            assert time.monotonic() < deadline
            time.sleep(0.1)
        assert state == "failed"
        with app_engine.connect() as db:
            row = db.execute(
                text("SELECT error_code, result FROM pel.jobs WHERE id = :j"), {"j": job_id}
            ).one()
        assert row.error_code == "not_authorized"
        assert row.result is None  # the generated text is discarded
    finally:
        fake.hold.set()
        new_grant(migrator, "user-analyst-a")
