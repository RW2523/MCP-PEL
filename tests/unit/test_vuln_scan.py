"""The dependency scan sends names and versions only, and never calls a partial answer clean."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx2
import pytest

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = [("npm", "react", "19.3.0"), ("PyPI", "httpx2", "1.0.0")]


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("vuln_scan", ROOT / "tools" / "vuln_scan.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _ask(results: list[dict[str, Any]], sent: list[Any] | None = None) -> Any:
    def answer(request: httpx2.Request) -> httpx2.Response:
        if sent is not None:
            sent.append(json.loads(request.content))
        return httpx2.Response(200, json={"results": results})

    with httpx2.Client(transport=httpx2.MockTransport(answer)) as http:
        return _tool().query(http, PACKAGES)


def test_only_names_and_versions_are_sent() -> None:
    sent: list[Any] = []
    assert _ask([{}, {"vulns": [{"id": "GHSA-x"}]}], sent) == [[], ["GHSA-x"]]
    assert sent == [
        {
            "queries": [
                {"package": {"ecosystem": "npm", "name": "react"}, "version": "19.3.0"},
                {"package": {"ecosystem": "PyPI", "name": "httpx2"}, "version": "1.0.0"},
            ]
        }
    ]


@pytest.mark.parametrize("results", [[{}, {"next_page_token": "more"}], [{}]])
def test_a_partial_answer_is_an_error_not_a_clean_scan(results: list[dict[str, Any]]) -> None:
    with pytest.raises(RuntimeError, match="incomplete"):
        _ask(results)


def test_every_locked_npm_package_is_scanned() -> None:
    lock = json.loads((ROOT / "console" / "package-lock.json").read_text(encoding="utf-8"))
    locked = {
        (path.rsplit("node_modules/", 1)[1], entry["version"])
        for path, entry in lock["packages"].items()
        if path
    }
    assert {(n, v) for e, n, v in _tool().pinned() if e == "npm"} == locked
