"""Certify adapter manifests (D1, ADR-0040): the static checks, with every gap named.

    uv run python tools/certify_adapter.py                 # every manifest in adapters/manifests
    uv run python tools/certify_adapter.py <manifest.toml> # one manifest (a draft too)

Exit status 0 only when every manifest given is certified. The dynamic checks (lifecycle,
refusals, cancellation) run in tests/contract and, for device adapters, on the Spark.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.sdk.certify import certify_manifest  # noqa: E402


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv] or sorted((ROOT / "adapters/manifests").glob("*.toml"))
    failed = 0
    for path in paths:
        report = certify_manifest(path, ROOT)
        print("\n".join(report.lines()))
        failed += not report.ok
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
