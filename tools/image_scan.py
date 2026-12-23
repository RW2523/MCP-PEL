"""Scan every container image MCP-PEL runs with Trivy, locally (owner-approved 2026-12-21).

Reads the pinned images from the deployment files (compose, model profiles, OpenShell lock),
scans each one already on this Spark for known vulnerabilities in OS packages and language
libraries, and writes docs/IMAGE_SCAN.md. Only Trivy's vulnerability database is downloaded; no
image, file or host detail leaves the Spark.

    uv run python tools/image_scan.py

Trivy 0.77.0 (ARM64), checksum-verified, in ~/.local/share/mcp-pel/tools/trivy-0.77.0.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TRIVY = Path.home() / ".local/share/mcp-pel/tools/trivy-0.77.0/bin/trivy"
CACHE = Path.home() / ".local/share/mcp-pel/tools/trivy-cache"
REPORT = ROOT / "docs" / "IMAGE_SCAN.md"
LEVELS = ("CRITICAL", "HIGH", "MEDIUM", "LOW")


def pinned_images() -> list[tuple[str, str]]:
    """(where it is pinned, image reference) for every image MCP-PEL runs."""
    found: list[tuple[str, str]] = []
    compose = (ROOT / "deploy/compose.yaml").read_text()
    found += [("compose", m) for m in re.findall(r"image: (\S+@sha256:[0-9a-f]{64})", compose)]
    for profile in sorted((ROOT / "deploy/model-profiles").glob("*.sh")):
        match = re.search(r"^IMAGE=(\S+)$", profile.read_text(), re.M)
        if match:
            found.append((profile.name, match.group(1)))
    lock = json.loads((ROOT / "deploy/openshell/openshell.lock.json").read_text())

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str) and re.fullmatch(r"\S+@sha256:[0-9a-f]{64}", value):
            found.append(("openshell lock", value))

    walk(lock)
    # Final stabilization: the monitoring stack and the K3s image lock (E6, ADR-0030).
    monitoring = (ROOT / "deploy/monitoring/monitoring.sh").read_text()
    pinned = re.findall(r"^[A-Z_]*IMAGE=(\S+@sha256:[0-9a-f]{64})$", monitoring, re.M)
    found += [("monitoring.sh", m) for m in pinned]
    k3s = json.loads((ROOT / "deploy/k3s/k3s.lock.json").read_text())
    for value in (k3s.get("images") or {}).values():
        if isinstance(value, str) and re.fullmatch(r"\S+@sha256:[0-9a-f]{64}", value):
            found.append(("k3s lock", value))
    unique: dict[str, str] = {}
    for where, ref in found:
        unique.setdefault(ref, where)
    return [(where, ref) for ref, where in unique.items()]


def scan(ref: str) -> dict[str, Any]:
    ran = subprocess.run(  # noqa: S603 - a fixed, checksum-verified binary and fixed arguments
        [str(TRIVY), "image", "--quiet", "--format", "json", "--scanners", "vuln",
         "--skip-version-check", "--cache-dir", str(CACHE), "--timeout", "30m", ref],
        capture_output=True, text=True, timeout=3600, check=False,
    )  # fmt: skip
    if ran.returncode != 0:
        return {"error": ran.stderr.strip().splitlines()[-1][:200] if ran.stderr else "failed"}
    result: dict[str, Any] = json.loads(ran.stdout)
    return result


def scan_binary(path: Path) -> dict[str, Any]:
    """The K3s binary (Go modules it was built from), scanned in place: nothing is pulled."""
    ran = subprocess.run(  # noqa: S603 - a fixed, checksum-verified binary and fixed arguments
        [str(TRIVY), "rootfs", "--quiet", "--format", "json", "--scanners", "vuln",
         "--skip-version-check", "--skip-db-update", "--cache-dir", str(CACHE), str(path)],
        capture_output=True, text=True, timeout=3600, check=False,
    )  # fmt: skip
    if ran.returncode != 0:
        return {"error": ran.stderr.strip().splitlines()[-1][:200] if ran.stderr else "failed"}
    result: dict[str, Any] = json.loads(ran.stdout)
    return result


K3S_BINARY = Path.home() / ".local/share/mcp-pel/k3s/v1.36.8+k3s1/k3s-arm64"


def summarize(document: dict[str, Any]) -> tuple[Counter[str], Counter[str], str]:
    total: Counter[str] = Counter()
    fixable: Counter[str] = Counter()
    for target in document.get("Results", []) or []:
        for vuln in target.get("Vulnerabilities", []) or []:
            level = vuln.get("Severity", "UNKNOWN")
            total[level] += 1
            if vuln.get("FixedVersion"):
                fixable[level] += 1
    metadata = document.get("Metadata", {}).get("OS", {}) or {}
    os_name = f"{metadata.get('Family', '?')} {metadata.get('Name', '')}".strip()
    return total, fixable, os_name


def main() -> int:
    if not TRIVY.is_file():
        print(f"Trivy not found at {TRIVY}", file=sys.stderr)
        return 2
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    rows = []
    worst = 0
    for where, ref in pinned_images():
        document = scan(ref)
        if "error" in document:
            rows.append(f"| `{ref[:60]}…` | {where} | — | scan failed: {document['error']} | | |")
            continue
        total, fixable, os_name = summarize(document)
        worst += total["CRITICAL"]
        counts = " / ".join(str(total[level]) for level in LEVELS)
        fixed = " / ".join(str(fixable[level]) for level in LEVELS)
        short = ref if len(ref) < 70 else ref[:47] + "…" + ref[-12:]
        rows.append(f"| `{short}` | {where} | {os_name} | {counts} | {fixed} | |")
        print(f"{where}: {counts}")
    if K3S_BINARY.is_file():
        document = scan_binary(K3S_BINARY)
        if "error" in document:
            failed = document["error"]
            rows.append(f"| `k3s-arm64 v1.36.8+k3s1` | k3s lock | — | scan failed: {failed} | | |")
        elif not document.get("Results"):
            # Trivy recognised no packages: the K3s binary is a self-extracting bundle. Not
            # analysed is not clean, so it is not reported as zero findings.
            rows.append(
                "| `k3s-arm64 v1.36.8+k3s1` (binary) | k3s lock | — | not analysed: "
                "Trivy finds no packages in this self-extracting bundle | | |"
            )
            print("k3s binary: not analysed")
        else:
            total, fixable, _ = summarize(document)
            worst += total["CRITICAL"]
            counts = " / ".join(str(total[level]) for level in LEVELS)
            fixed = " / ".join(str(fixable[level]) for level in LEVELS)
            name = "`k3s-arm64 v1.36.8+k3s1` (binary)"
            rows.append(f"| {name} | k3s lock | Go modules | {counts} | {fixed} | |")
            print(f"k3s binary: {counts}")
    lines = [
        "# Container image scan (Trivy)",
        "",
        f"Run {datetime.now(UTC):%Y-%m-%d %H:%M} UTC by `tools/image_scan.py` with Trivy 0.77.0 "
        "(ARM64 release, SHA-256 checked against the release's checksum list; its sigstore "
        "signature was not checked because cosign is not installed). Owner-approved. Only "
        "Trivy's vulnerability database was downloaded; images were scanned locally.",
        "",
        "Counts are known vulnerabilities in OS packages and language libraries, as "
        'critical / high / medium / low; "fixable" means the advisory names a fixed version.',
        "",
        "| Image | Pinned in | OS | Found (C / H / M / L) | Fixable (C / H / M / L) | |",
        "|---|---|---|---|---|---|",
        *rows,
        "",
        "Most findings in large vendor images (CUDA, PyTorch, vLLM) sit in OS packages and "
        "libraries the image ships but MCP-PEL's use does not reach; a finding here is a reason "
        "to update the pin after re-running the device tests, not proof of exposure. Every "
        "container runs without network egress, as a non-root user, read-only, with no "
        "capabilities.",
    ]
    # Keep the hand-written assessment: a regenerated table must not erase the judgement on it.
    previous = REPORT.read_text(encoding="utf-8") if REPORT.is_file() else ""
    kept = previous[previous.index("\n## Assessment") :] if "\n## Assessment" in previous else ""
    REPORT.write_text("\n".join(lines).rstrip() + "\n" + kept, encoding="utf-8")
    print(f"wrote {REPORT.relative_to(ROOT)}; critical findings: {worst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
