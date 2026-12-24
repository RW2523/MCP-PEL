"""W2 on this DGX Spark (ADR-0036): conversations in the workspace with the real models.

A workspace session (real Keycloak) sends messages; each becomes one gateway call under the
person's own context: auto → ``ask`` with the real Qwen4-35B-A3B-FP8 planner on vLLM, text →
``generate_text`` on MCP-PEL's Ollama with the conversation as context. One model per test (each
starts its own gateway, which stops what it started), so the two never share memory. Opt-in:
``make spark-smoke``. Synthetic data only.
"""

from __future__ import annotations

import subprocess
import time
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.adapters.vllm import VllmAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import new_grant, serve
from tests.services.test_w1_workspace import Person

pytestmark = pytest.mark.spark
FINISHED = {"succeeded", "failed", "canceled", "timed_out", "unavailable"}


def containers() -> list[str]:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return out.split()


def ok(response: Any, status: int = 200) -> Any:
    assert response.status_code == status, (response.status_code, response.text)
    return response.json()


def settle(person: Person, mid: str, seconds: float = 900) -> tuple[dict[str, Any], float]:
    started = time.monotonic()
    while True:
        shown = dict(ok(person.get(f"/api/v1/answers/{mid}")))
        if shown["state"] in FINISHED:
            return shown, time.monotonic() - started
        assert time.monotonic() - started < seconds, shown
        time.sleep(2)


def test_an_auto_message_with_the_real_planner(
    real_settings: Settings, identities: dict[str, Any], migrator: Engine
) -> None:
    assert "mcp-pel-vllm-qwen4" not in containers(), "this test owns the planner's lifecycle"
    new_grant(migrator, "user-analyst-a")
    settings = real_settings.model_copy(update={"enable_workspace": True})
    server = serve(build_real_gateway(settings, adapters={"vllm-qwen4": VllmAdapter()}), settings)
    live = next(server)
    try:
        person = Person(live, identities, "analyst-a")
        assert ok(person.get("/api/v1/session"))["modes"] == ["auto"]
        cid = ok(person.request("POST", "/api/v1/conversations", {"title": "Device W2"}), 201)["id"]
        sent = ok(person.request("POST", f"/api/v1/conversations/{cid}/messages", {
            "body": "What is the average salary in engineering?", "mode": "auto"}), 201)  # fmt: skip
        shown, seconds = settle(person, sent["answer"]["id"])
        print(f"\nauto ({seconds:.0f} s incl. cold start): {shown.get('result')}")
        assert shown["state"] == "succeeded", shown
        result = shown["result"]
        assert result["intent"] == "private_aggregate"
        (release,) = result["releases"]
        receipt = release["release"]["receipt_id"]
        assert ok(person.request("POST", f"/api/v1/receipts/{receipt}/verify", {}))["valid"]
        if result["answer"] is not None:
            assert result["grounded"] is True

        small = ok(person.request("POST", f"/api/v1/conversations/{cid}/messages", {
            "body": "What is the average salary in legal?", "mode": "auto"}), 201)  # fmt: skip
        shown, seconds = settle(person, small["answer"]["id"])
        print(f"small group ({seconds:.0f} s): {shown.get('result')}")
        assert shown["state"] == "succeeded", shown
        assert shown["result"]["releases"] == []  # below the minimum group size: nothing released

        view = ok(person.get(f"/api/v1/conversations/{cid}"))
        assert [m["role"] for m in view["messages"]] == ["user", "assistant"] * 2
        ok(person.request("DELETE", f"/api/v1/conversations/{cid}"))
    finally:
        next(server, None)
    assert "mcp-pel-vllm-qwen4" not in containers()


def test_text_messages_with_context_on_the_real_text_model(
    real_settings: Settings, identities: dict[str, Any]
) -> None:
    assert "mcp-pel-ollama" not in containers(), "this test owns the text model's lifecycle"
    settings = real_settings.model_copy(update={"enable_workspace": True})
    server = serve(build_real_gateway(settings, adapters={"ollama": OllamaAdapter()}), settings)
    live = next(server)
    try:
        person = Person(live, identities, "employee-a")
        cid = ok(person.request("POST", "/api/v1/conversations", {"title": "Device W2 text"}),
                 201)["id"]  # fmt: skip
        path = f"/api/v1/conversations/{cid}/messages"
        first = ok(person.request("POST", path, {
            "body": "My synthetic project is called Bluefin. Reply with one short sentence.",
            "mode": "text"}), 201)  # fmt: skip
        shown, cold = settle(person, first["answer"]["id"])
        print(f"\nfirst text ({cold:.0f} s incl. cold start): {shown.get('result')}")
        assert shown["state"] == "succeeded", shown
        follow = ok(person.request("POST", path, {
            "body": "What is my synthetic project called? Answer with the name only.",
            "mode": "text"}), 201)  # fmt: skip
        assert follow["context"]["turns_included"] == 2
        shown, warm = settle(person, follow["answer"]["id"])
        print(f"follow-up ({warm:.0f} s warm): {shown.get('result')}")
        assert shown["state"] == "succeeded", shown
        assert "bluefin" in shown["result"]["text"].lower()  # the earlier turn reached the model
        assert shown["result"]["model"] == "qwen4-35b-a3b"
        ok(person.request("DELETE", f"/api/v1/conversations/{cid}"))
    finally:
        next(server, None)
    assert "mcp-pel-ollama" not in containers()
