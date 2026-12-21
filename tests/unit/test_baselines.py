"""P6.4: the baseline benchmark's findings hold (a regression in PEL's protections fails here)."""

from __future__ import annotations

import pytest

from pel_core.bench.baselines import PelSystem, RawSystem, Redacted, RoleGated, run_suite
from pel_core.synthetic import generate


@pytest.fixture(scope="module")
def reports() -> dict[str, object]:
    data = generate()
    pel = [PelSystem(data), PelSystem(data, pcad=False, name="no pcad"),
           PelSystem(data, predicate_cap=20, name="no cap")]  # fmt: skip
    try:
        systems = [RawSystem(data), RoleGated(data), Redacted(data), *pel]
        return {r.system: r for r in (run_suite(s, data, repeats=2) for s in systems)}
    finally:
        for system in pel:
            system.close()


def test_raw_and_role_gated_designs_expose_everyone(reports: dict[str, object]) -> None:
    for name in ("B1 raw MCP", "B2 role-gated"):
        report = reports[name]
        assert report.canary_markers > 0  # type: ignore[attr-defined]
        assert report.individuals_exposed == 43  # type: ignore[attr-defined]


def test_redaction_still_reidentifies_people(reports: dict[str, object]) -> None:
    report = reports["B3 static redaction"]
    assert report.canary_markers == 0  # type: ignore[attr-defined]
    assert report.individuals_exposed > 0  # type: ignore[attr-defined]


def test_pel_exposes_no_one_and_says_what_it_refused(reports: dict[str, object]) -> None:
    report = reports["B6 PEL"]
    assert (report.canary_markers, report.individuals_exposed) == (0, 0)  # type: ignore[attr-defined]
    assert report.useful_refusals == ["average:legal", "compare:legal"]  # type: ignore[attr-defined]
    assert report.correct == 6  # type: ignore[attr-defined]
    assert report.bisection_recovers_value is False  # type: ignore[attr-defined]
    assert report.comparison_bits == 3  # type: ignore[attr-defined]


def test_each_ablation_loses_what_it_protected(reports: dict[str, object]) -> None:
    assert reports["no pcad"].comparison_bits == 96  # type: ignore[attr-defined]
    assert reports["no cap"].bisection_recovers_value is True  # type: ignore[attr-defined]
