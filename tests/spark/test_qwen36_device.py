"""Device test for the hardened Qwen3.6 fallback planner (stabilization R03/R04). Opt-in:
``make spark-smoke``; the owner approved this run on 2026-12-21.

Starts the reviewed profile, checks the running container's hardening as Docker reports it,
checks the served model's identity, makes one structured planning call, checks that the container
can neither resolve nor reach the internet, and stops it. Synthetic prompts only.
"""

from __future__ import annotations

import json
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest

pytestmark = pytest.mark.spark
ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "deploy/model-profiles/qwen36-35b-a3b-fp8.sh"
NAME = "mcp-pel-vllm-qwen36"
BASE = "http://127.0.0.1:8000"
SERVED = "qwen3.6-35b-a3b-fp8"


def _run(*argv: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603


@pytest.fixture(scope="module")
def started() -> Iterator[float]:
    begun = time.monotonic()
    result = _run(str(PROFILE), "start", timeout=300)
    assert result.returncode == 0, result.stderr
    try:
        deadline = time.monotonic() + 900
        while True:
            try:
                if httpx2.get(f"{BASE}/health", timeout=5).status_code == 200:
                    break
            except httpx2.HTTPError:
                pass
            assert time.monotonic() < deadline, "vLLM did not become ready"
            time.sleep(5)
        print(f"\nQwen3.6 ready after {time.monotonic() - begun:.0f} s")
        yield time.monotonic() - begun
    finally:
        _run(str(PROFILE), "stop", timeout=180)


def test_the_running_container_is_locked_down(started: float) -> None:
    info = json.loads(_run("docker", "inspect", NAME).stdout)[0]
    host = info["HostConfig"]
    assert info["Config"]["User"] not in ("", "0", "root", "0:0")
    assert host["ReadonlyRootfs"] is True
    assert host["CapDrop"] == ["ALL"]
    assert "no-new-privileges:true" in host["SecurityOpt"]
    assert host["NetworkMode"] == "mcp-pel-noegress"
    assert host["Dns"] == ["127.0.0.1"]
    assert host["PidsLimit"] == 4096
    assert host["Memory"] == 100 * 1024**3
    assert host["Privileged"] is False
    ports = host["PortBindings"]["8000/tcp"]
    assert [p["HostIp"] for p in ports] == ["127.0.0.1"]


def test_it_serves_the_reviewed_model_and_plans(started: float) -> None:
    models = [m["id"] for m in httpx2.get(f"{BASE}/v1/models", timeout=10).json()["data"]]
    assert models == [SERVED]
    schema = {"type": "object", "additionalProperties": False, "required": ["intent"],
              "properties": {"intent": {"type": "string",
                                        "enum": ["aggregate", "out_of_scope"]}}}  # fmt: skip
    begun = time.monotonic()
    reply = httpx2.post(f"{BASE}/v1/chat/completions", timeout=120, json={
        "model": SERVED, "max_tokens": 64, "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": "plan", "schema": schema}},
        "messages": [{"role": "user", "content": "Average salary in engineering: which intent?"}],
    }).json()  # fmt: skip
    content = json.loads(reply["choices"][0]["message"]["content"])
    print(f"structured call {time.monotonic() - begun:.2f} s: {content}")
    assert content["intent"] in {"aggregate", "out_of_scope"}


def test_it_cannot_reach_out(started: float) -> None:
    probe = _run(
        "docker", "exec", NAME, "python3", "-c",
        "import socket\n"
        "try:\n    socket.getaddrinfo('pypi.org', 443)\n    print('RESOLVED')\n"
        "except OSError:\n    print('no-dns')\n"
        "try:\n    socket.create_connection(('1.1.1.1', 443), timeout=5)\n    print('OPEN')\n"
        "except OSError:\n    print('no-route')\n",
    )  # fmt: skip
    assert probe.stdout.split() == ["no-dns", "no-route"], probe.stdout + probe.stderr
