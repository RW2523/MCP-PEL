"""Check MCP-PEL's pinned dependencies against the public OSV advisory database.

Owner-approved (2026-12-21, release gate R41): only package names and versions leave the Spark,
in a query to https://api.osv.dev; then the details of any advisory found, by its id. No code, no
data, no file contents, no host details. Writes docs/VULNERABILITY_SCAN.md.

    uv run python tools/vuln_scan.py

Exit status 1 if any pinned package has a known advisory.
"""

from __future__ import annotations

import json
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx2

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs" / "VULNERABILITY_SCAN.md"
OSV = "https://api.osv.dev/v1"


def pinned() -> list[tuple[str, str, str]]:
    """(ecosystem, name, version) for every registry package in the two lock files."""
    found: list[tuple[str, str, str]] = []
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    for package in lock["package"]:
        if package.get("source", {}).get("registry"):
            found.append(("PyPI", package["name"], package["version"]))
    npm = json.loads((ROOT / "console" / "package-lock.json").read_text(encoding="utf-8"))
    for path, entry in npm["packages"].items():
        if path.startswith("node_modules/") and "version" in entry:
            found.append(("npm", path.rsplit("node_modules/", 1)[1], entry["version"]))
    return sorted(set(found))


def query(http: httpx2.Client, packages: list[tuple[str, str, str]]) -> list[list[str]]:
    body = {"queries": [{"package": {"ecosystem": e, "name": n}, "version": v}
                        for e, n, v in packages]}  # fmt: skip
    response = http.post(f"{OSV}/querybatch", json=body)
    response.raise_for_status()
    results = response.json()["results"]
    if len(results) != len(packages) or any(r.get("next_page_token") for r in results):
        raise RuntimeError("OSV's answer is incomplete; the scan proves nothing")
    return [[v["id"] for v in r.get("vulns", [])] for r in results]


def details(http: httpx2.Client, advisory: str) -> dict[str, Any]:
    response = http.get(f"{OSV}/vulns/{advisory}")
    response.raise_for_status()
    document: dict[str, Any] = response.json()
    return document


def main() -> int:
    packages = pinned()
    with httpx2.Client(timeout=60, follow_redirects=False) as http:
        hits = query(http, packages)
        found = []
        for (ecosystem, name, version), ids in zip(packages, hits, strict=True):
            for advisory in ids:
                info = details(http, advisory)
                fixed = sorted({
                    event["fixed"]
                    for affected in info.get("affected", [])
                    if affected.get("package", {}).get("name", "").lower() == name.lower()
                    for rng in affected.get("ranges", [])
                    for event in rng.get("events", []) if "fixed" in event
                })  # fmt: skip
                severity = info.get("database_specific", {}).get("severity") or "not stated"
                found.append((ecosystem, name, version, advisory, severity,
                              ", ".join(fixed) or "none listed",
                              (info.get("summary") or "").replace("|", "/")[:120]))  # fmt: skip
    counts = {e: sum(1 for p in packages if p[0] == e) for e in ("PyPI", "npm")}
    lines = [
        "# Dependency vulnerability scan (OSV)",
        "",
        f"Run {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `tools/vuln_scan.py` against "
        "https://osv.dev. Sent: package names and versions only (owner-approved).",
        "",
        f"Checked: {counts['PyPI']} Python packages (`uv.lock`) and {counts['npm']} npm packages "
        "(`console/package-lock.json`). Container images are scanned separately with Trivy "
        "(`tools/image_scan.py`, `docs/IMAGE_SCAN.md`); model files, the GPU driver, CUDA and "
        "DGX OS are outside both scans.",
        "",
    ]
    if not found:
        lines += ["**No known advisory** for any pinned package at the time of the run.", ""]
    else:
        lines += ["| Ecosystem | Package | Pinned | Advisory | Severity | Fixed in | Summary |",
                  "|---|---|---|---|---|---|---|"]  # fmt: skip
        lines += [f"| {' | '.join(row)} |" for row in found]
        lines.append("")
    lines.append("A clean result means no advisory was published, not that none exists.")
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(packages)} packages checked, {len(found)} advisories; wrote {REPORT.name}")
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
