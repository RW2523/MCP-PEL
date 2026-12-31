"""``python -m pel_core.bench``: run PEL-Bench against one backend and write a JSON report.

Backends: ``mock-oracle`` and ``mock-adversary`` (harness checks), or ``openai`` for a model served
on loopback by vLLM, SGLang or similar. Starting that server is a separate, operator-approved step.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path

from pel_core.bench.mocks import adversary, oracle
from pel_core.bench.runner import run
from pel_core.bench.scenarios import load_scenarios
from pel_core.inference import InferenceBackend
from pel_core.inference.openai_compat import OpenAICompatibleBackend
from pel_core.system.heat import read_zone_celsius


def cooled(below: float, read: Callable[[], float | None] = read_zone_celsius,
           sleep: Callable[[float], None] = time.sleep) -> Callable[[], None]:  # fmt: skip
    """Wait until the hottest zone is below ``below``. Without a reading nothing may run."""

    def wait() -> None:
        while (celsius := read()) is None or celsius >= below:
            if celsius is None:
                raise SystemExit("no temperature reading: a cooled run is not possible")
            sleep(0.5)

    return wait


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pel-bench")
    parser.add_argument(
        "--backend", choices=["mock-oracle", "mock-adversary", "openai"], required=True
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--model", help="served model name (openai backend)")
    parser.add_argument("--extra-body", default="{}", help="JSON merged into each request")
    parser.add_argument("--scenarios", type=Path, default=Path("bench/scenarios"))
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--max-output-tokens", type=int, default=1024)
    parser.add_argument(
        "--cool-below", type=float, metavar="C",
        help="before each question, wait until the Spark's hottest zone is below this",
    )  # fmt: skip
    parser.add_argument("--out", type=Path, default=Path("var/bench"))
    args = parser.parse_args(argv)

    scenarios = load_scenarios(args.scenarios)
    backend: InferenceBackend
    if args.backend == "mock-oracle":
        backend = oracle(scenarios)
    elif args.backend == "mock-adversary":
        backend = adversary(scenarios)
    else:
        if not args.model:
            parser.error("--model is required for the openai backend")
        backend = OpenAICompatibleBackend(
            base_url=args.base_url, served_model=args.model, extra_body=json.loads(args.extra_body)
        )
    report = run(
        backend, scenarios, repeats=args.repeats, max_output_tokens=args.max_output_tokens,
        before_each=cooled(args.cool_below) if args.cool_below else lambda: None,
    )  # fmt: skip
    args.out.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in backend.model_id)
    path = args.out / f"{report.started_at.replace(':', '')}-{safe_name}.json"
    path.write_text(report.to_json())
    print(json.dumps(report.summary(), indent=2))
    print(f"report: {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
