"""P6.3 PCAD: deterministic variants, policy-feasibility filter, ranking; predicate contracts."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from pel_core.ledger.rules import check_disclosure
from pel_core.planner import Intent, PlanOutcome, ValidatedStep
from pel_core.planner.pcad import Candidate, comparison_in, rank, variants
from pel_core.schemas import OutputContract, ReasonCode, ReleaseFormat

AVERAGE = ValidatedStep(
    "compute_privately",
    {"operation": "calculate_average", "resource": "finance_db",
     "parameters": {"field": "salary_usd", "department": "engineering"}},
)  # fmt: skip
PLAN = PlanOutcome(Intent.PRIVATE_AGGREGATE, (AVERAGE,), None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Is the average salary in engineering above 120,000?", ("above", 120000)),
        ("is it more than $95000", ("above", 95000)),
        ("Are fewer than 20 people in sales?", ("below", 20)),
        ("average below 100000 or above 200000?", None),  # two directions: no rule fires
        ("What is the average salary in engineering?", None),
        ("above the line", None),
    ],
)
def test_comparisons_are_recognised_deterministically(text: str, expected: object) -> None:
    assert comparison_in(text) == expected


def test_a_comparison_gets_a_predicate_variant_with_the_same_cohort() -> None:
    planned, predicate = variants(PLAN, "Is engineering's average above 120000?")
    assert planned.steps == (AVERAGE,)
    (step,) = predicate.steps
    assert step.capability == "compare_privately"
    assert step.arguments == {**AVERAGE.arguments, "comparison": "above", "threshold": 120000}
    assert predicate.disclosure < planned.disclosure
    assert variants(PLAN, "What is the average?") == [Candidate("planned", (AVERAGE,))]


def test_ranking_prefers_least_disclosure_among_feasible_plans() -> None:
    candidates = variants(PLAN, "above 120000?")
    chosen, feasible = rank(candidates, lambda step: True)
    assert (chosen.name if chosen else None, feasible) == ("predicate", 2)
    chosen, feasible = rank(candidates, lambda s: s.capability != "compare_privately")
    assert (chosen.name if chosen else None, feasible) == ("planned", 1)  # predicate not allowed
    assert rank(candidates, lambda step: False) == (None, 0)


def test_a_boolean_contract_must_cap_repeated_thresholds() -> None:
    base = {"minimum_group_size": 10, "max_releases_per_grant": 50,
            "cumulative_disclosure_check": True}  # fmt: skip
    with pytest.raises(ValidationError, match="max_predicates_per_cohort"):
        OutputContract(formats=frozenset({ReleaseFormat.BOOLEAN}), **base)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="minimum_group_size"):
        OutputContract(formats=frozenset({ReleaseFormat.BOOLEAN}), max_predicates_per_cohort=3)
    contract = OutputContract(
        formats=frozenset({ReleaseFormat.BOOLEAN}),
        max_predicates_per_cohort=3,
        **base,  # type: ignore[arg-type]
    )
    members = frozenset(f"m{i}" for i in range(12))
    common = {"members": members, "contract": contract, "budget_used": 0, "earlier_cohorts": []}
    assert check_disclosure(**common, predicate_repeats=2) is None  # type: ignore[arg-type]
    assert check_disclosure(**common, predicate_repeats=3) is ReasonCode.BUDGET_EXHAUSTED  # type: ignore[arg-type]
