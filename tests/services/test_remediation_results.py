"""Remediation S1: a stored job result is released again only while the caller still holds the
grant the job ran under and is still permitted every tool whose output it carries. Revocation and
expiry apply to stored results, not only to running jobs (invariant 2)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text

from pel_core.cli import revoke_grant
from tests.services.conftest import LiveReal, Tokens, new_grant
from tests.services.test_p45_ask import FakePlanner, aggregate, live_ask, planner

pytestmark = pytest.mark.services
__all__ = ["live_ask", "planner"]  # fixtures used here


@pytest.fixture(autouse=True)
def _live_grant_afterwards(migrator: Engine) -> Iterator[None]:
    """These tests revoke or expire the analyst's grant; later modules expect a live one."""
    yield
    new_grant(migrator, "user-analyst-a")


def finished(live: LiveReal, token: str, request: str) -> str:
    """Run an ask to completion without fetching its result; return the job id."""
    body = live.call(token, "ask", {"request": request, "wait_seconds": 20})["structuredContent"]
    deadline = time.monotonic() + 30
    while body["state"] not in {"succeeded", "failed", "canceled", "timed_out"}:
        assert time.monotonic() < deadline, body
        time.sleep(0.2)
        body = live.call(token, "get_job_status", {"job_id": body["job_id"]})["structuredContent"]
    assert body["state"] == "succeeded", body
    return str(body["job_id"])


def fetch(live: LiveReal, token: str, job_id: str) -> dict[str, Any]:
    return live.call(token, "get_job_result", {"job_id": job_id})


def refused(out: dict[str, Any]) -> bool:
    body = out.get("structuredContent") or {}
    return (
        out.get("isError") is True and body.get("code") == "POLICY_DENIED" and "result" not in body
    )


def test_a_stored_result_is_released_while_its_grant_is_live(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    job = finished(live_ask, token, "What is the average salary in engineering?")
    out = fetch(live_ask, token, job)
    assert out.get("isError") is not True, out
    assert out["structuredContent"]["result"]["releases"]


def test_a_revoked_grant_cannot_fetch_a_stored_result(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    job = finished(live_ask, token, "What is the average salary in engineering?")
    revoke_grant(migrator, grant)
    assert refused(fetch(live_ask, tokens.password("pel-test-runner", "analyst-a"), job))


def test_a_new_grant_does_not_reopen_a_result_released_under_an_old_one(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    job = finished(live_ask, token, "What is the average salary in engineering?")
    new_grant(migrator, "user-analyst-a")  # revokes the first, issues another
    assert refused(fetch(live_ask, tokens.password("pel-test-runner", "analyst-a"), job))


def test_an_expired_grant_cannot_fetch_a_stored_result(
    live_ask: LiveReal, tokens: Tokens, planner: FakePlanner, migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    planner.plans = [{"intent": "private_aggregate", "steps": [aggregate("engineering")]}]
    job = finished(live_ask, token, "What is the average salary in engineering?")
    with migrator.begin() as db:
        db.execute(
            text("UPDATE pel.grants SET expires_at = now() - interval '1 second' WHERE id = :g"),
            {"g": grant},
        )
    assert refused(fetch(live_ask, tokens.password("pel-test-runner", "analyst-a"), job))
