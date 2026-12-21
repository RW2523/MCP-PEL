"""Measure worker-pool throughput on this Spark (E2, ADR-0021).

Runs the real-mode gateway in this process with local inference on. MCP-PEL's own Ollama starts on
demand and stops when the gateway closes. It drives synthetic jobs over real loopback HTTP, as an
MCP host would, and prints a Markdown table:

1. the CPU pool alone: 16 mock jobs of 200 ms from two people;
2. the LLM pool alone: one warm-up text job (model load), then 4 text jobs (cap 1, in series);
3. both at once: 12 mock jobs while 4 text jobs run (within the per-person limit of 8).
   With pools, the CPU jobs should not wait behind the GPU work.

    uv run python tools/measure_pools.py <report.json>
"""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from tools.browser_harness import _serve  # noqa: E402
from tools.demo import Demo, grant  # noqa: E402
from tools.measure import wait_state  # noqa: E402

from pel_core.db.engine import make_engine  # noqa: E402
from pel_core.gateway.app import build_real_gateway  # noqa: E402
from pel_core.settings import Settings  # noqa: E402

PROMPT = "In one short sentence, say what a private compute server is for."


def submit_mock(demo: Demo, tokens: list[str], each: int = 8) -> list[tuple[str, str]]:
    jobs = []
    for token in tokens:
        for value in range(each):
            body = demo.call(token, "submit_mock_task", {"duration_ms": 200, "value": value})
            jobs.append((token, body["structuredContent"]["job_id"]))
    return jobs


def submit_text(demo: Demo, token: str, n: int) -> list[tuple[str, str]]:
    jobs = []
    for index in range(n):
        body = demo.call(token, "generate_text", {"prompt": f"{PROMPT} ({index})",
                                                  "max_tokens": 48, "wait_seconds": 0})  # fmt: skip
        if body.get("isError"):
            raise SystemExit(f"generate_text refused: {body['structuredContent']}")
        jobs.append((token, body["structuredContent"]["job_id"]))
    return jobs


def finish(demo: Demo, jobs: list[tuple[str, str]], seconds: float) -> tuple[float, list[str]]:
    started = time.perf_counter()
    states = [wait_state(demo, t, j, {"succeeded", "failed", "canceled"}, seconds) for t, j in jobs]
    return time.perf_counter() - started, states


def main() -> int:
    report = Path(sys.argv[1])
    settings = Settings.from_operator_file().model_copy(
        update={"policy_dir": ROOT / "policies", "enable_local_inference": True}
    )
    identities = json.loads((settings.secrets_dir / "dev-identities.json").read_text())
    gateway = build_real_gateway(settings)
    server = _serve(gateway.app, settings.port)
    demo = Demo(settings, identities)
    migrator = make_engine(settings, "migrator", pool_size=1)
    results: dict[str, Any] = {"measured_at": datetime.now(UTC).isoformat()}
    try:
        grant(migrator, "user-analyst-a")
        grant(migrator, "user-employee-a")
        analyst, colleague = demo.token("analyst-a"), demo.token("employee-a")
        gateway.start_worker()
        pools = gateway.jobs.pools
        if pools is None:
            raise SystemExit("the gateway has no pool file")
        results["pools"] = {name: spec.model_dump() for name, spec in pools.pools.items()}

        started = time.perf_counter()
        mock = submit_mock(demo, [analyst, colleague])
        _, states = finish(demo, mock, 120)
        alone = time.perf_counter() - started
        results["cpu_pool_alone"] = {"jobs": 16, "succeeded": states.count("succeeded"),
                                     "seconds": round(alone, 2),
                                     "jobs_per_second": round(16 / alone, 2)}  # fmt: skip

        started = time.perf_counter()
        warm = submit_text(demo, analyst, 1)
        _, states = finish(demo, warm, 600)
        results["llm_warm_up_incl_model_load"] = {
            "seconds": round(time.perf_counter() - started, 2), "state": states[0]}  # fmt: skip

        started = time.perf_counter()
        text = submit_text(demo, analyst, 4)
        _, states = finish(demo, text, 600)
        llm = time.perf_counter() - started
        results["llm_pool_alone"] = {"jobs": 4, "succeeded": states.count("succeeded"),
                                     "seconds": round(llm, 2),
                                     "seconds_per_job": round(llm / 4, 2)}  # fmt: skip

        started = time.perf_counter()
        # Within the per-person limit of 8 unfinished jobs: the analyst has 4 text + 4 CPU.
        text = submit_text(demo, analyst, 4)
        mock = submit_mock(demo, [analyst], 4) + submit_mock(demo, [colleague], 8)
        _, mock_states = finish(demo, mock, 120)
        mixed_cpu = time.perf_counter() - started
        _, text_states = finish(demo, text, 600)
        results["both_pools_at_once"] = {
            "cpu_jobs": len(mock), "cpu_succeeded": mock_states.count("succeeded"),
            "cpu_seconds": round(mixed_cpu, 2),
            "cpu_jobs_per_second": round(len(mock) / mixed_cpu, 2),
            "llm_jobs": 4, "llm_succeeded": text_states.count("succeeded"),
            "all_seconds": round(time.perf_counter() - started, 2),
        }  # fmt: skip
    finally:
        server.should_exit = True
        gateway.close()
        migrator.dispose()
    report.write_text(json.dumps(results, indent=2) + "\n")
    print("| Measurement | Result |\n|---|---|")
    for key, value in results.items():
        print(f"| {key} | {json.dumps(value)} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
