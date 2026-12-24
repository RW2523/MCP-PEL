"""Measure the inference backends on this Spark (F2, ADR-0034) and record the numbers.

For each backend named: stop it if running, start it with its reviewed profile, time the start
until the server answers and the model is loaded (cold start), record how far ``MemAvailable``
fell, run the fixed suites of ``pel_core.inference.suites`` through the same OpenAI-compatible
client for every engine, then stop it again. Synthetic prompts only; nothing is logged but the
numbers. Results are merged into ``deploy/inference/backend_measurements.json``, which backend
selection reads, so the file is reviewed and committed like a lock file.

``--reference vllm-qwen3-8b`` measures the same Qwen3-8B-FP8 files on vLLM (a measurement-only
profile, never registered), for an engine-to-engine comparison; it is stored under
``references`` and never used for selection.

Starting and stopping MCP-PEL's own model servers is an operator step:

    uv run python tools/measure_backends.py trtllm-qwen3-8b ollama-qwen4
    uv run python tools/measure_backends.py --reference vllm-qwen3-8b
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.inference import ChatMessage, TextRequest  # noqa: E402
from pel_core.inference.backends import BACKENDS, MEASUREMENTS, backend  # noqa: E402
from pel_core.inference.openai_compat import OpenAICompatibleBackend  # noqa: E402
from pel_core.inference.suites import SUITE_VERSION, benchmark, evaluate  # noqa: E402

PROFILES = ROOT / "deploy" / "model-profiles"
NO_THINKING = {"chat_template_kwargs": {"enable_thinking": False}}
SERVERS: dict[str, dict[str, Any]] = {
    "ollama-qwen4": {"profile": "ollama.sh", "port": 11435, "health": "/api/version",
                     "extra": {"reasoning_effort": "none"}},
    "vllm-qwen4": {"profile": "qwen4-35b-a3b-fp8.sh", "port": 8000, "health": "/health",
                   "extra": NO_THINKING},
    "vllm-qwen36": {"profile": "qwen36-35b-a3b-fp8.sh", "port": 8000, "health": "/health",
                    "extra": NO_THINKING},
    "trtllm-qwen3-8b": {"profile": "trtllm-qwen3-8b-fp8.sh", "port": 8355, "health": "/health",
                        "extra": NO_THINKING},
}  # fmt: skip
REFERENCES: dict[str, dict[str, Any]] = {
    "vllm-qwen3-8b": {"profile": "reference-vllm-qwen3-8b-fp8.sh", "port": 8357,
                      "health": "/health", "extra": NO_THINKING, "served": "qwen3-8b-fp8",
                      "engine": "vllm", "model": "Qwen3-8B-FP8", "precision": "FP8"},
}  # fmt: skip


def available_gib() -> float:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 2**20
    raise SystemExit("MemAvailable not found")


def profile(name: str, action: str) -> None:
    subprocess.run([str(PROFILES / name), action], check=action == "start",  # noqa: S603
                   capture_output=True, timeout=180)  # fmt: skip


def wait_healthy(port: int, path: str, limit: float) -> None:
    import httpx2

    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            if httpx2.get(f"http://127.0.0.1:{port}{path}", timeout=5).status_code == 200:
                return
        except httpx2.HTTPError:
            pass
        time.sleep(2)
    raise SystemExit(f"not healthy on {port} after {limit:.0f} s")


def measure(server: dict[str, Any], served: str) -> dict[str, float]:
    profile(server["profile"], "stop")
    time.sleep(5)
    before = available_gib()
    started = time.monotonic()
    profile(server["profile"], "start")
    wait_healthy(server["port"], server["health"], 1800)
    client = OpenAICompatibleBackend(
        base_url=f"http://127.0.0.1:{server['port']}/v1", served_model=served,
        extra_body=server["extra"],
    )  # fmt: skip
    # The first answer loads the model where the server loads it lazily (Ollama).
    client.generate_text(TextRequest(messages=(ChatMessage(role="user", content="Hi"),),
                                     max_output_tokens=1, timeout_seconds=600))  # fmt: skip
    cold = time.monotonic() - started
    try:
        numbers = {"cold_start_seconds": round(cold, 1)}
        numbers |= benchmark(client.generate_text)
        numbers["memory_gib"] = round(max(0.0, before - available_gib()), 1)
        numbers |= evaluate(client.generate_text, client.generate_structured)
        return numbers
    finally:
        profile(server["profile"], "stop")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="measure_backends")
    parser.add_argument("backends", nargs="*", choices=[b.id for b in BACKENDS])
    parser.add_argument("--reference", action="append", default=[], choices=list(REFERENCES))
    parser.add_argument("--out", type=Path, default=MEASUREMENTS)
    args = parser.parse_args(argv)
    try:
        document: dict[str, Any] = json.loads(args.out.read_text())
    except (OSError, ValueError):
        document = {}
    document.setdefault("backends", {})
    document.setdefault("references", {})
    for backend_id in args.backends:
        entry = backend(backend_id)
        if entry is None:
            raise SystemExit(f"unknown backend {backend_id}")
        numbers = measure(SERVERS[backend_id], entry.served_model)
        document["backends"][backend_id] = numbers
        print(backend_id, json.dumps(numbers), flush=True)
    for name in args.reference:
        ref = REFERENCES[name]
        numbers = measure(ref, ref["served"])
        document["references"][name] = {
            "engine": ref["engine"], "model": ref["model"], "precision": ref["precision"],
            **numbers,
        }  # fmt: skip
        print(name, json.dumps(numbers), flush=True)
    document["measured_on"] = datetime.now(UTC).date().isoformat()
    document["suite"] = SUITE_VERSION
    document["hardware"] = "DGX Spark GB10, 121 GiB unified memory, driver 580.159.03, CUDA 13.0"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
