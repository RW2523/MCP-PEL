"""Operator tools keep their records (earlier audit, deferred item D10).

``tools/ollama_import.py`` rewrote its lock file with only the models named on that run, so
importing one more model silently dropped the provenance of the others.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ollama_import", ROOT / "tools/ollama_import.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_an_import_keeps_the_other_models_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    tool = _tool()
    lock = tmp_path / "ollama-models.lock.json"
    lock.write_text(
        json.dumps({"source": "x", "models": {"nomic-embed-text:latest": {"bytes": 1}}})
    )
    monkeypatch.setattr(tool, "LOCK", lock)
    kept = tool._existing_lock()
    assert kept["models"] == {"nomic-embed-text:latest": {"bytes": 1}}


def test_a_missing_lock_starts_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool = _tool()
    monkeypatch.setattr(tool, "LOCK", tmp_path / "absent.json")
    assert tool._existing_lock()["models"] == {}
