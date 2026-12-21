"""P9: the committed SBOM and licence report match the pinned locks (no drift)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_the_sbom_and_licence_report_match_the_locks() -> None:
    spec = importlib.util.spec_from_file_location("sbom", ROOT / "tools" / "sbom.py")
    assert spec is not None
    assert spec.loader is not None
    sbom = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sbom)
    document, report = sbom.build()
    assert (ROOT / "release" / "sbom.cdx.json").read_text() == document
    assert (ROOT / "docs" / "LICENSES.md").read_text() == report
    components = json.loads(document)["components"]
    kinds = {c["type"] for c in components}
    assert {"library", "container", "application", "machine-learning-model"} <= kinds
    images = {c["name"] for c in components if c["type"] == "container"}
    assert {"postgres", "quay.io/keycloak/keycloak", "ollama/ollama",
            "quay.io/ai-openshell/supervisor"} <= images  # fmt: skip
