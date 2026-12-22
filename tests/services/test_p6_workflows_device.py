"""P6.1 on this DGX Spark: the department_brief workflow with real embeddings and the real Qwen4
writing the brief. Opt-in: ``make spark-smoke``."""

from __future__ import annotations

import secrets
import subprocess
import time

import pytest
from sqlalchemy import Engine

from pel_core.adapters.ollama import OllamaAdapter
from pel_core.gateway.app import build_real_gateway
from pel_core.secrets import read_secret
from pel_core.settings import Settings
from pel_core.vector import QdrantStore
from tests.services.conftest import Tokens, drop_collection, new_grant, serve
from tests.services.test_p5_documents import TRAVEL, index

pytestmark = pytest.mark.spark


def running() -> bool:
    argv = ["docker", "ps", "--format", "{{.Names}}"]  # fixed and read-only
    out = subprocess.run(argv, capture_output=True, text=True, check=True).stdout  # noqa: S603
    return "mcp-pel-ollama" in out.split()


def test_department_brief_on_the_gpu(
    real_settings: Settings, tokens: Tokens, migrator: Engine
) -> None:
    assert not running(), "stop mcp-pel-ollama first; this test owns its lifecycle"
    new_grant(migrator, "user-analyst-a")
    vectors = QdrantStore(
        api_key=read_secret(real_settings.secrets_dir, "qdrant_api_key"),
        collection=(collection := f"pel_device_{secrets.token_hex(4)}"),
    )
    gateway = build_real_gateway(
        real_settings, adapters={"ollama": OllamaAdapter()}, vectors=vectors
    )
    server = serve(gateway, real_settings)
    live = next(server)
    try:
        token = tokens.password("pel-test-runner", "analyst-a")
        index(live, token, TRAVEL)
        started = time.monotonic()
        body = live.call(
            token,
            "run_workflow",
            {
                "workflow": "department_brief_v1",
                "inputs": {"department": "engineering", "topic": "hotel limit per night"},
            },
        )
        body = body["structuredContent"]  # fmt: skip
        deadline = time.monotonic() + 400
        while body["state"] != "succeeded":
            assert body["state"] in {"queued", "running", "retry_wait"}, body
            assert time.monotonic() < deadline
            time.sleep(1)
            body = live.call(token, "get_job_status", {"job_id": body["job_id"]})[
                "structuredContent"]  # fmt: skip
            if body["state"] == "succeeded":
                body = live.call(token, "get_job_result", {"job_id": body["job_id"]})[
                    "structuredContent"]  # fmt: skip
        result = body["result"]
        print(
            f"\nworkflow in {time.monotonic() - started:.0f} s: {result['outputs']}; "
            f"fallbacks {result['fallbacks_used']}; label {result['label']}"
        )
        assert result["outputs"]["average"] > 0
        assert result["label"] == "L2"
        assert {e["node"] for e in result["lineage"]} >= {"average", "policy"}
        assert any(e.get("receipt_id") for e in result["lineage"])
    finally:
        server.close()
        drop_collection(real_settings, collection)
    assert not running()
