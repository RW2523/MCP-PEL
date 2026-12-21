"""P6.3: compare_privately against the real ledger, and PCAD choosing it inside ask."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, text

from tests.services.conftest import LiveReal, Tokens, new_grant
from tests.services.test_p45_ask import FakePlanner, aggregate, ask, live_ask, planner  # noqa: F401  (fixtures)

pytestmark = pytest.mark.services


@pytest.fixture(autouse=True)
def fresh_yes_no_ledger(migrator: Engine) -> None:
    """The yes/no cap counts across the tenant (R36), and nothing resets it; each test starts
    from a ledger with no earlier yes/no answers (synthetic data only)."""
    with migrator.begin() as db:
        db.execute(text("DELETE FROM pel.disclosure_events WHERE capability = 'compare_privately'"))


def compare(
    live: LiveReal,
    token: str,
    threshold: int,
    department: str = "engineering",
    comparison: str = "above",
) -> dict[str, Any]:
    arguments = {**aggregate(department)["arguments"], "comparison": comparison,
                 "threshold": threshold}  # fmt: skip
    return dict(live.call(token, "compare_privately", arguments))


def test_a_predicate_releases_one_bit_with_a_receipt(
    live_real: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    value = live_real.call(token, "compute_privately", aggregate("engineering")["arguments"])[
        "structuredContent"]["result"]["value"]  # fmt: skip
    above = compare(live_real, token, value - 1)["structuredContent"]
    below = compare(live_real, token, value + 1)["structuredContent"]
    assert (above["result"]["holds"], below["result"]["holds"]) == (True, False)
    assert above["release"]["format"] == "boolean"
    assert above["release"]["receipt_id"]
    assert "value" not in above["result"]
    with app_engine.connect() as db:
        recorded = db.execute(text(
            "SELECT count(*) FROM pel.disclosure_events WHERE grant_id = :g "
            "AND capability = 'compare_privately'"), {"g": grant}).scalar_one()  # fmt: skip
    assert recorded == 2


def test_bisection_is_stopped_by_the_per_cohort_cap(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    for threshold in (100000, 150000, 125000):
        assert compare(live_real, token, threshold).get("isError") is not True
    fourth = compare(live_real, token, 137500)["structuredContent"]
    assert fourth["code"] == "RELEASE_DENIED"
    other_cohort = compare(live_real, token, 100000, department="sales")
    assert other_cohort.get("isError") is not True  # the cap is per cohort


def test_small_groups_and_other_roles_get_nothing(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    analyst = tokens.password("pel-test-runner", "analyst-a")
    assert compare(live_real, analyst, 1, department="legal")["structuredContent"]["code"] == (
        "RELEASE_DENIED"
    )
    employee = tokens.password("pel-test-runner", "employee-a")
    assert compare(live_real, employee, 1)["structuredContent"]["code"] == "POLICY_DENIED"


def test_pcad_answers_a_comparison_with_the_predicate(
    live_ask: LiveReal,
    tokens: Tokens,
    planner: FakePlanner,
    migrator: Engine,
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    result = ask(live_ask, token, "Is the average salary in engineering above 120,000?")
    assert result["pcad"] == {"candidates": 2, "feasible": 2, "chosen": "predicate"}
    assert result["steps"] == [{"capability": "compare_privately", "outcome": "succeeded"}]
    (release,) = result["releases"]
    assert release["release"]["format"] == "boolean"
    holds = release["result"]["holds"]
    expected = "Yes" if holds else "No"
    assert result["answer"].startswith(f"{expected}: the average salary in engineering is")
    assert planner.rounds.count("interpretation") == 0  # fixed wording, no model


def test_without_a_comparison_the_planned_value_is_kept(
    live_ask: LiveReal,
    tokens: Tokens,
    planner: FakePlanner,
    migrator: Engine,
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    result = ask(live_ask, token, "What is the average salary in engineering?")
    assert result["pcad"]["chosen"] == "planned"
    assert result["releases"][0]["release"]["format"] == "aggregate"


def test_a_new_grant_does_not_reset_the_yes_no_cap(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    """Stabilization R36 (owner decision): the cap counts across the tenant. Before, a fresh grant
    (or a second analyst) got three more answers about the same group."""
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    for threshold in (100000, 150000, 125000):
        assert compare(live_real, token, threshold).get("isError") is not True
    new_grant(migrator, "user-analyst-a")  # a new policy grant for the same person
    again = compare(live_real, token, 137500)["structuredContent"]
    assert again["code"] == "RELEASE_DENIED"
    assert compare(live_real, token, 100000, department="sales").get("isError") is not True
