"""The capability inventory is generated, complete and never claims more than its evidence."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from capability_inventory import (  # type: ignore[import-not-found]  # noqa: E402
    TARGET,
    problems,
    render,
    strongest,
)

REAL = {"service": "tests/services/test_w4_automation.py"}


def test_the_inventory_matches_the_code_and_its_evidence() -> None:
    assert TARGET.read_text() == render(), "run: uv run python tools/capability_inventory.py"


@pytest.mark.parametrize(("tools", "evidence", "problem"), [
    (["list_my_jobs"], {}, "no evidence entry"),
    ([], {"list_my_jobs": REAL}, "not a tool"),
    (["list_my_jobs"], {"list_my_jobs": {"service": "tests/services/gone.py"}}, "does not exist"),
    (["no_such_tool"], {"no_such_tool": REAL}, "never names it"),
    (["list_my_jobs"], {"list_my_jobs": {**REAL, "hardware": REAL["service"],
                                         "hardware_on": "2026-12-24"}}, "not a device test"),
    (["list_my_jobs"], {"list_my_jobs": {**REAL, "changed_since": "x"}}, "without a hardware run"),
    (["list_my_jobs"], {"list_my_jobs": {**REAL, "verified": True}}, "unknown field"),
])  # fmt: skip
def test_a_claim_without_evidence_is_an_error(
    tools: list[str], evidence: dict[str, Any], problem: str
) -> None:
    assert any(problem in p for p in problems(tools, evidence))


def test_a_change_after_the_hardware_run_takes_the_label_away() -> None:
    ran = {**REAL, "hardware": "x", "hardware_on": "2026-12-24"}
    assert strongest(ran) == "hardware-verified"
    assert strongest({**ran, "changed_since": "ADR-0046"}) == "service-tested"
    assert strongest({**ran, "changed_since": "x", "browser": "y"}) == "browser-tested"
    assert strongest({}) == "implemented"
