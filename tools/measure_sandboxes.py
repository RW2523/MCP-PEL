"""Compare the two agent sandbox backends on this Spark (E3, ADR-0022).

For each backend: 10 trivial computations (``result = 1``: the fixed cost of one sandboxed run)
and 10 small real ones (the mean of 10,000 numbers). Prints a Markdown table of medians and
maxima. Synthetic code only; needs the ``mcp-pel-openshell-gateway`` user service.

    uv run python tools/measure_sandboxes.py
"""

from __future__ import annotations

import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.agents.openshell import OpenShellConfig, OpenShellSandbox  # noqa: E402
from pel_core.sandbox.compute import ConfinedSandbox  # noqa: E402

CASES = {
    "trivial": ("result = 1", {}),
    "mean of 10,000": ("result = sum(inputs['v']) / len(inputs['v'])", {"v": list(range(10_000))}),
}


def main() -> int:
    backends = {
        "openshell": OpenShellSandbox(OpenShellConfig.default(ROOT)),
        "confined": ConfinedSandbox(Path(tempfile.mkdtemp(prefix="measure-compute-"))),
    }
    print("| Backend | Case | Median s | Max s | OK |\n|---|---|---|---|---|")
    for name, box in backends.items():
        if not box.healthy():
            print(f"| {name} | unavailable | | | |")
            continue
        for case, (code, inputs) in CASES.items():
            seconds, ok = [], 0
            for _ in range(10):
                started = time.perf_counter()
                result = box.run(code, inputs, timeout_seconds=30)
                seconds.append(time.perf_counter() - started)
                ok += bool(result.ok)
            print(f"| {name} | {case} | {statistics.median(seconds):.3f} | {max(seconds):.3f} "
                  f"| {ok}/10 |")  # fmt: skip
        box.reap()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
