"""F1 self-service tools over HTTP (ADR-0033): Keycloak tokens, Cedar, the PostgreSQL ledger and
real signed receipts. Each answer is about the caller; a revoked grant shows no limits."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import Engine

from pel_core.cli import revoke_grant
from tests.services.conftest import LiveReal, Tokens, new_grant

pytestmark = pytest.mark.services
AVERAGE = {
    "operation": "calculate_average",
    "resource": "finance_db",
    "parameters": {"field": "salary_usd", "department": "engineering"},
}


def tool(live: LiveReal, token: str, name: str, arguments: Any = None) -> dict[str, Any]:
    result = live.call(token, name, arguments or {})
    assert not result.get("isError"), result
    return dict(result["structuredContent"])


def test_the_analyst_sees_their_grant_limits_and_receipts(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    grant = new_grant(migrator, "user-analyst-a")
    token = tokens.password("pel-test-runner", "analyst-a")
    mine = tool(live_real, token, "get_my_permissions")
    assert mine["user_id"] == "user-analyst-a"
    assert mine["grant_id"] == grant
    assert mine["purpose"] == "financial_reporting"
    assert mine["grant_expires_at"] is not None
    assert "compute_privately" in {t["name"] for t in mine["tools"]}

    def aggregate_limits() -> dict[str, Any]:
        releases = tool(live_real, token, "get_disclosure_status")["releases"]
        return dict(next(r for r in releases if r["tool"] == "compute_privately"))

    before = aggregate_limits()
    assert (before["minimum_group_size"], before["releases_per_grant"]) == (10, 50)
    assert before["used_by_this_grant"] == 0
    released = tool(live_real, token, "compute_privately", AVERAGE)
    assert aggregate_limits()["used_by_this_grant"] == 1
    receipt_id = released["release"]["receipt_id"]
    verified = tool(
        live_real, token, "verify_receipt",
        {"receipt_id": receipt_id, "response_json": json.dumps(released)},
    )  # fmt: skip
    assert (verified["valid"], verified["response_checked"]) == (True, True)
    assert verified["policy_id"] == "financial_reporting_v1"

    # Another tenant's analyst cannot tell that the receipt exists.
    other = tokens.password("pel-test-runner-b", "analyst-b")
    theirs = tool(live_real, other, "verify_receipt", {"receipt_id": receipt_id})
    assert (theirs["valid"], theirs["problem"], theirs["capability"]) == (False, "not_found", None)

    # Revoked: no grant, so no release limits apply any more, and the receipt still verifies.
    revoke_grant(migrator, grant)
    after = tool(live_real, token, "get_disclosure_status")
    assert after["releases"] == []
    assert tool(live_real, token, "verify_receipt", {"receipt_id": receipt_id})["valid"] is True
    new_grant(migrator, "user-analyst-a")  # later modules expect a live grant


def test_an_employee_sees_only_their_own_tools_and_no_release_limits(
    live_real: LiveReal, tokens: Tokens
) -> None:
    token = tokens.password("pel-test-runner", "employee-a")
    mine = tool(live_real, token, "get_my_permissions")
    assert mine["user_id"] == "user-employee-a"
    assert "compute_privately" not in {t["name"] for t in mine["tools"]}
    assert tool(live_real, token, "get_disclosure_status")["releases"] == []
    status = tool(live_real, token, "get_system_status")
    assert status["emergency_stop"] is False
    assert status["state"] in {"ok", "degraded"}
    assert {t["tool"] for t in status["tools"]} == {t["name"] for t in mine["tools"]}
    text = json.dumps(status)
    assert "analyst" not in text  # no other person or role appears


def test_the_tools_are_hidden_from_an_unenrolled_device(
    live_real: LiveReal, tokens: Tokens
) -> None:
    token = tokens.password("pel-unenrolled", "analyst-a")
    result = live_real.call(token, "get_my_permissions", {})
    assert result.get("isError") is True
