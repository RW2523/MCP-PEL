"""Measure one configuration of the planner's vLLM server on this Spark (ADR-0059).

An operator step, for one configuration at a time. It refuses to run unless a hardware record
shows that the cooling gate (docs/FINAL_ACCEPTANCE_CHECKLIST.md, B0) has passed in the last day,
and it stops the model at 85 °C. Synthetic questions only.

    uv run python tools/measure_planner.py validated --gate-record <hardware log>
    uv run python tools/measure_planner.py moe_triton --gate-record <hardware log>
    uv run python tools/measure_planner.py --compare

Each run starts the server, checks that it really runs the configuration asked for and that vLLM
ignored none of it, then measures speed, four requests at once, answer quality, PEL-Bench (tool
accuracy, task completion, security), memory and the highest temperature, and stops the server.
Results: ``var/bench/planner/<configuration>.json``. ``--compare`` reads them and runs nothing.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.adapters.vllm import QWEN4_NO_THINKING, SERVED, VllmAdapter  # noqa: E402
from pel_core.adapters.vllm_switches import VALIDATED, parse_switches, variant  # noqa: E402
from pel_core.bench.runner import run as run_bench  # noqa: E402
from pel_core.bench.scenarios import load_scenarios  # noqa: E402
from pel_core.bench.variants import gate_refusal, verdict, without_effect  # noqa: E402
from pel_core.inference.openai_compat import OpenAICompatibleBackend  # noqa: E402
from pel_core.inference.suites import benchmark, evaluate  # noqa: E402
from pel_core.system.heat import read_gpu_celsius, read_zone_celsius  # noqa: E402

OUT = ROOT / "var" / "bench" / "planner"
STOP_C = 85.0
START_BELOW_C = 60.0
CONTAINER = "mcp-pel-vllm-qwen4"


def hottest() -> float:
    readings = [c for c in (read_gpu_celsius(), read_zone_celsius()) if c is not None]
    if not readings:
        raise SystemExit("no temperature reading: refusing to run")
    return max(readings)


class Watch(threading.Thread):
    """Reads the temperature every second; at the limit it stops the server at once."""

    def __init__(self, adapter: VllmAdapter) -> None:
        super().__init__(daemon=True)
        self.adapter, self.highest, self.tripped = adapter, 0.0, False
        self._done = threading.Event()

    def run(self) -> None:
        while not self._done.wait(1.0):
            try:
                now = hottest()
            except SystemExit:
                now = STOP_C  # blind is as bad as hot
            self.highest = max(self.highest, now)
            if now >= STOP_C:
                self.tripped = True
                self.adapter.stop()
                return

    def finish(self) -> None:
        self._done.set()
        self.join(5)


def available_gib() -> float:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 2**20
    raise SystemExit("MemAvailable not found")


def docker(*arguments: str) -> str:
    done = subprocess.run(["/usr/bin/docker", *arguments], capture_output=True,  # noqa: S603
                          text=True, check=True, timeout=60)  # fmt: skip
    return done.stdout + done.stderr


def measure(switches: tuple[str, ...], repeats: int) -> dict[str, Any]:
    adapter = VllmAdapter(switches=switches)
    while hottest() >= START_BELOW_C:
        time.sleep(5)
    before = available_gib()
    watch = Watch(adapter)
    watch.start()
    try:
        started = time.monotonic()
        adapter.start()
        if not adapter.health().healthy or (adapter.variant or VALIDATED) != variant(switches):
            raise SystemExit(f"{variant(switches)} did not start; see the vLLM log")
        numbers: dict[str, Any] = {"cold_start_seconds": round(time.monotonic() - started, 1)}
        if ignored := without_effect(docker("logs", CONTAINER)):
            raise SystemExit("vLLM ignored a setting:\n" + "\n".join(ignored))
        client = OpenAICompatibleBackend(base_url="http://127.0.0.1:8000/v1", served_model=SERVED,
                                         extra_body=QWEN4_NO_THINKING)  # fmt: skip
        numbers |= benchmark(client.generate_text)
        numbers |= evaluate(client.generate_text, client.generate_structured)
        numbers |= run_bench(client, load_scenarios(ROOT / "bench/scenarios"),
                             repeats=repeats).summary()  # fmt: skip
        numbers["memory_gib"] = round(max(0.0, before - available_gib()), 1)
    finally:
        watch.finish()
        adapter.stop()
    if watch.tripped:
        raise SystemExit(f"stopped at {watch.highest:.0f} °C: this run does not count")
    return numbers | {"max_celsius": watch.highest}


def compare() -> int:
    found = {p.stem: json.loads(p.read_text()) for p in sorted(OUT.glob("*.json"))}
    base = found.pop(VALIDATED, None)
    if base is None:
        raise SystemExit("measure the validated configuration first")
    for name, numbers in found.items():
        good, reasons = verdict(numbers, base)
        print(f"{name}: {'may be proposed' if good else 'rejected'}")
        for key in ("tokens_per_second", "concurrent_tokens_per_second", "latency_p50_s",
                    "action_correct_rate", "overall_completion_rate", "memory_gib",
                    "max_celsius"):  # fmt: skip
            print(f"  {key}: {numbers.get(key)} (validated {base.get(key)})")
        for reason in reasons:
            print(f"  - {reason}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="measure_planner")
    parser.add_argument("configuration", nargs="?", help="validated, or comma-separated switches")
    parser.add_argument("--gate-record", type=Path, help="a log written by tools/hardware_watch.py")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--compare", action="store_true", help="only read earlier results")
    args = parser.parse_args(argv)
    if args.compare:
        return compare()
    if not args.configuration or args.gate_record is None:
        parser.error("a configuration and --gate-record are required")
    switches = () if args.configuration == VALIDATED else parse_switches(args.configuration)
    with args.gate_record.open(encoding="utf-8") as record:
        refusal = gate_refusal(record, datetime.now(UTC))
    if refusal is not None:
        raise SystemExit(f"refusing to use the GPU: {refusal}")
    running = docker("ps", "--format", "{{.Names}}").split()
    ours = tuple(f"mcp-pel-{app}" for app in ("vllm", "ollama", "comfyui", "trtllm"))
    models = [name for name in running if name.startswith(ours)]
    if models:
        raise SystemExit(f"stop these first, or the numbers mean nothing: {', '.join(models)}")
    numbers = measure(switches, args.repeats)
    numbers["measured_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{variant(switches)}.json").write_text(json.dumps(numbers, indent=2) + "\n")
    print(json.dumps(numbers, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
