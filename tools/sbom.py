"""Generate the software bill of materials and the licence report from the pinned locks (P9).

    uv run python tools/sbom.py           # writes release/sbom.cdx.json and docs/LICENSES.md
    uv run python tools/sbom.py --check   # exit 1 if either differs from what the locks give

Sources, all already in the repository or the environment (nothing is fetched):
- Python: uv.lock, with each licence from the installed package's metadata;
- console: console/package-lock.json (licences as npm records them);
- containers: every image pinned by digest in deploy/ (compose and reviewed profiles);
- OpenShell: deploy/openshell/openshell.lock.json (binary SHA-256s);
- models: deploy/model-profiles/*-models.lock.json and the vLLM profiles' pinned revisions.
Deterministic (no timestamps), so the committed files can be checked for drift.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SBOM = ROOT / "release" / "sbom.cdx.json"
REPORT = ROOT / "docs" / "LICENSES.md"
COPYLEFT = re.compile(r"\b(A?GPL|LGPL|SSPL|EUPL|MPL|CDDL|EPL)\b", re.IGNORECASE)
IMAGE = re.compile(r"([a-z0-9][a-z0-9./_-]*(?::[A-Za-z0-9._-]+)?)@(sha256:[0-9a-f]{64})")
IMAGE_LICENCES = {
    "postgres": "PostgreSQL",
    "quay.io/keycloak/keycloak": "Apache-2.0",
    "qdrant/qdrant": "Apache-2.0",
    "ollama/ollama": "MIT",
    "vllm/vllm-openai": "Apache-2.0",
    "quay.io/ai-openshell/supervisor": "Apache-2.0",
    "quay.io/ai-openshell/sandbox": "Apache-2.0",
    "python": "PSF-2.0",
    "nvcr.io/nvidia/k8s-device-plugin": "Apache-2.0",
    "prom/prometheus": "Apache-2.0",
    "grafana/grafana": "AGPL-3.0-only",
}
"""Licences of the images' main software, as their projects publish them (reviewed when pinned)."""


REVIEWED_LICENCES = {
    "cedarpy": "Apache-2.0",
    # ADR-0050: Apache-2.0 code; the wheels also contain espeak-ng (GPL-3.0-or-later).
    "sherpa-onnx": "Apache-2.0 AND GPL-3.0-or-later",
    "sherpa-onnx-core": "Apache-2.0 AND GPL-3.0-or-later",
}
"""Packages whose metadata names no licence: read from the licence file they install."""


def python_licence(name: str) -> str:
    if name in REVIEWED_LICENCES:
        return REVIEWED_LICENCES[name]
    try:
        meta = metadata.metadata(name)
    except metadata.PackageNotFoundError:
        return "not installed here"
    expression = meta.get("License-Expression")
    if expression:
        return str(expression)
    classifiers = [c.split("::")[-1].strip() for c in meta.get_all("Classifier") or []
                   if c.startswith("License ::") and "OSI Approved ::" in c]  # fmt: skip
    if classifiers:
        return " OR ".join(sorted(set(classifiers)))
    licence = (meta.get("License") or "").strip()
    return licence.splitlines()[0][:60] if licence else "unknown"


def python_components() -> list[dict[str, Any]]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    out = []
    for package in lock["package"]:
        name, version = package["name"], package.get("version", "")
        if package.get("source", {}).get("editable") or package.get("source", {}).get("virtual"):
            continue  # this project itself
        out.append({"type": "library", "name": name, "version": version,
                    "purl": f"pkg:pypi/{name}@{version}",
                    "licenses": [{"expression": python_licence(name)}],
                    "properties": [{"name": "mcp-pel:ecosystem", "value": "python"}]})  # fmt: skip
    return sorted(out, key=lambda c: c["name"])


def npm_components() -> list[dict[str, Any]]:
    lock = json.loads((ROOT / "console" / "package-lock.json").read_text())
    out = []
    for path, package in lock.get("packages", {}).items():
        if not path:
            continue  # the console itself
        name = path.split("node_modules/")[-1]
        out.append({"type": "library", "name": name, "version": package.get("version", ""),
                    "purl": f"pkg:npm/{name}@{package.get('version', '')}",
                    "licenses": [{"expression": package.get("license", "unknown")}],
                    "properties": [
                        {"name": "mcp-pel:ecosystem", "value": "npm"},
                        {"name": "mcp-pel:dev", "value": str(bool(package.get("dev")))},
                    ]})  # fmt: skip
    return sorted(out, key=lambda c: c["name"])


def image_components() -> list[dict[str, Any]]:
    found: dict[str, str] = {}
    for path in sorted((ROOT / "deploy").rglob("*")):
        if path.suffix in {".yaml", ".sh", ".json", ".toml", ".in"} and path.is_file():
            for reference, digest in IMAGE.findall(path.read_text()):
                found[f"{reference}@{digest}"] = str(path.relative_to(ROOT))
    out = []
    for full, source in sorted(found.items()):
        reference, digest = full.split("@")
        repo = reference.rsplit(":", 1)[0] if ":" in reference.split("/")[-1] else reference
        if repo == "18.7-trixie":
            repo = "postgres"
        licence = next((v for k, v in IMAGE_LICENCES.items() if repo.endswith(k) or repo == k),
                       "see image")  # fmt: skip
        out.append({"type": "container", "name": repo, "version": digest,
                    "purl": f"pkg:oci/{repo.split('/')[-1]}@{digest}",
                    "hashes": [{"alg": "SHA-256", "content": digest.split(":")[1]}],
                    "licenses": [{"expression": licence}],
                    "properties": [{"name": "mcp-pel:pinned-in", "value": source}]})  # fmt: skip
    return out


def openshell_components() -> list[dict[str, Any]]:
    lock = json.loads((ROOT / "deploy/openshell/openshell.lock.json").read_text())
    return [{"type": "application", "name": f"openshell/{Path(path).name}",
             "version": lock["version"], "hashes": [{"alg": "SHA-256", "content": digest}],
             "licenses": [{"expression": lock["license"]}],
             "externalReferences": [{"type": "distribution", "url": lock["release"]}]}
            for path, digest in sorted(lock["binaries"].items())]  # fmt: skip


def k3s_components() -> list[dict[str, Any]]:
    path = ROOT / "deploy" / "k3s" / "k3s.lock.json"
    if not path.is_file():
        return []
    k3s = json.loads(path.read_text())["k3s"]
    return [{"type": "application", "name": f"k3s/{name}", "version": k3s["version"],
             "hashes": [{"alg": "SHA-256", "content": digest.removeprefix("sha256:")}],
             "licenses": [{"expression": k3s["licence"]}],
             "properties": [{"name": "mcp-pel:source", "value": "deploy/k3s/k3s.lock.json"}]}
            for name, digest in sorted(k3s["files"].items())]  # fmt: skip


def model_components() -> list[dict[str, Any]]:
    out = []
    ollama = json.loads((ROOT / "deploy/model-profiles/ollama-models.lock.json").read_text())
    for name, model in sorted(ollama["models"].items()):
        digest = str(model["layers"].get("model", "")).removeprefix("sha256:")
        out.append({"type": "machine-learning-model", "name": f"ollama/{name}",
                    "version": digest[:12], "hashes": [{"alg": "SHA-256", "content": digest}],
                    "licenses": [{"expression": "see model license layer"}]})  # fmt: skip
    comfy = json.loads((ROOT / "deploy/model-profiles/comfyui-models.lock.json").read_text())
    for name, model in sorted(comfy["checkpoints"].items()):
        out.append({"type": "machine-learning-model", "name": f"comfyui/{name}",
                    "version": model["sha256"][:12],
                    "hashes": [{"alg": "SHA-256", "content": model["sha256"]}],
                    "licenses": [{"expression": "CreativeML-OpenRAIL-M (inferred)"}]})  # fmt: skip
    video = comfy.get("video", {})  # W3 (ADR-0038): Wan 2.2 TI2V 5B
    for name, model in sorted((n, m) for n, m in video.items() if isinstance(m, dict)):
        out.append({"type": "machine-learning-model", "name": f"comfyui/{model['folder']}/{name}",
                    "version": model["sha256"][:12],
                    "hashes": [{"alg": "SHA-256", "content": model["sha256"]}],
                    "licenses": [{"expression": "Apache-2.0"}]})  # fmt: skip
    speech = json.loads((ROOT / "deploy/model-profiles/speech-models.lock.json").read_text())
    licences = {"parakeet-tdt-0.6b-v3-int8": "CC-BY-4.0",
                "kokoro-multi-lang-v1_0": "Apache-2.0 AND GPL-3.0-or-later"}  # fmt: skip
    for model, entry in sorted(speech["models"].items()):  # A1 (ADR-0050)
        for name, pin in sorted(entry["files"].items()):
            if name.endswith((".onnx", ".bin")):
                out.append({"type": "machine-learning-model", "name": f"speech/{model}/{name}",
                            "version": pin["sha256"][:12],
                            "hashes": [{"alg": "SHA-256", "content": pin["sha256"]}],
                            "licenses": [{"expression": licences[model]}]})  # fmt: skip
    draft = ROOT / "deploy/model-profiles/tuned-qwen4-35b-a3b-fp8.draft.sha256"  # ADR-0059
    weights = {n: d for d, n in (line.split() for line in draft.read_text().splitlines())}
    digest = weights["model.safetensors"]
    out.append({"type": "machine-learning-model", "name": "huggingface/Qwen4-35B-A3B-Dflash2",
                "version": "162f0a55", "hashes": [{"alg": "SHA-256", "content": digest}],
                "licenses": [{"expression": "Apache-2.0"}]})  # fmt: skip
    for profile in sorted((ROOT / "deploy/model-profiles").glob("qwen*.sh")):
        text = profile.read_text()
        revision = re.search(r"revision `?([0-9a-f]{8,40})", text)
        model = re.search(r"WEIGHTS=\"\$HOME/\.local/share/mcp-pel/models/([^\"]+)\"", text)
        if model:
            out.append({"type": "machine-learning-model", "name": f"huggingface/{model.group(1)}",
                        "version": revision.group(1) if revision else "see profile",
                        "licenses": [{"expression": "Apache-2.0"}],
                        "properties": [{"name": "mcp-pel:profile",
                                        "value": str(profile.relative_to(ROOT))}]})  # fmt: skip
    return out


def build() -> tuple[str, str]:
    groups = {
        "Python packages (uv.lock)": python_components(),
        "Console packages (console/package-lock.json)": npm_components(),
        "Container images (pinned by digest)": image_components(),
        "NVIDIA OpenShell binaries": openshell_components(),
        "K3s (orchestrated mode, E6)": k3s_components(),
        "Models": model_components(),
    }
    components = [c for group in groups.values() for c in group]
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    sbom = {
        "bomFormat": "CycloneDX", "specVersion": "1.6", "version": 1,
        "metadata": {"component": {"type": "application", "name": project["name"],
                                   "version": project["version"]}},
        "components": components,
    }  # fmt: skip
    lines = [
        "# Licences of MCP-PEL's dependencies",
        "",
        "Generated by `tools/sbom.py` from the pinned locks; `--check` fails if it drifts.",
        "The SBOM is `release/sbom.cdx.json` (CycloneDX 1.6). Copyleft or unknown licences are",
        "flagged; a flag is a prompt to review how the component is used, not a finding.",
        "",
    ]
    for title, items in groups.items():
        lines += [f"## {title} ({len(items)})", "", "| Component | Version | Licence | Flag |",
                  "|---|---|---|---|"]  # fmt: skip
        for item in items:
            licence = item["licenses"][0]["expression"]
            flag = ("copyleft: review use" if COPYLEFT.search(licence)
                    else "unknown: review" if licence in ("unknown", "not installed here")
                    else "")  # fmt: skip
            version = item["version"] if len(item["version"]) < 24 else item["version"][:19] + "…"
            lines.append(f"| {item['name']} | {version} | {licence} | {flag} |")
        lines.append("")
    lines += [
        "## Review of the flags (2026-12-21)",
        "",
        "- psycopg, psycopg-binary (LGPL-3.0): imported unmodified as a library; replacing them",
        "  stays possible, which is what the LGPL asks of a program that uses them.",
        "- certifi, pathspec (MPL-2.0): file-level copyleft; used unmodified.",
        "- lightningcss (MPL-2.0): a build-time CSS tool for the console; not shipped in the",
        "  built pages. Only the linux-arm64-gnu binary is installed on this Spark.",
        "- cedarpy: its metadata states no licence; the licence file it installs is Apache-2.0",
        "  (read 2026-12-27).",
        "- grafana/grafana (AGPL-3.0-only, final stabilization): the optional monitoring UI,",
        "  run unmodified as its own container on loopback; MCP-PEL neither links nor",
        "  redistributes it. Offering it to others over a network brings the AGPL's obligations.",
        '- "not installed here": packages for other platforms (Windows, browsers\' JS runtime)',
        "  that the lock lists but this Spark does not install.",
        "",
        "## Outside this list",
        "",
        "- ComfyUI 0.28.2 (GPL-3.0) runs as a separate container built from",
        "  `deploy/comfyui/Dockerfile`; MCP-PEL talks to it over HTTP and does not link it.",
        "- NVIDIA driver, CUDA and DGX OS belong to the host, not to MCP-PEL.",
        "",
    ]
    return json.dumps(sbom, indent=2, sort_keys=True) + "\n", "\n".join(lines)


def main() -> int:
    sbom, report = build()
    if "--check" in sys.argv:
        same = SBOM.is_file() and SBOM.read_text() == sbom and REPORT.read_text() == report
        print(
            "SBOM and licence report match the locks" if same else "out of date: run tools/sbom.py"
        )
        return 0 if same else 1
    SBOM.parent.mkdir(exist_ok=True)
    SBOM.write_text(sbom)
    REPORT.write_text(report)
    count = len(json.loads(sbom)["components"])
    print(f"wrote {SBOM.relative_to(ROOT)} ({count} components) and {REPORT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
