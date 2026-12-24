"""F1 access requests over HTTP (ADR-0033, migration 0024): a person asks, only the owner's
``pelctl`` decides, and a request grants nothing until then."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import pytest
import sqlalchemy.exc
from sqlalchemy import Engine, text

from pel_core.access_requests import MAX_PENDING
from pel_core.cli import decide_access_request, list_access_requests
from tests.services.conftest import LiveReal, Tokens, new_grant
from tests.services.test_p8_console import server  # noqa: F401 (fixture)

pytestmark = pytest.mark.services
ASK = {"purpose": "financial_reporting", "minutes": 30, "reason": "Quarterly salary report"}


def _deny_open(migrator: Engine, user_id: str) -> None:
    with migrator.connect() as db:
        open_ids = db.execute(text(
            "SELECT id FROM pel.access_requests WHERE user_id = :u AND status = 'pending'"
        ), {"u": user_id}).scalars().all()  # fmt: skip
    for request_id in open_ids:
        with contextlib.suppress(ValueError):  # lapsed already
            decide_access_request(migrator, request_id, False, "test-cleanup")


@pytest.fixture(autouse=True)
def _no_open_requests(migrator: Engine) -> Iterator[None]:
    for user in ("user-analyst-a", "user-employee-a"):
        _deny_open(migrator, user)
    yield
    for user in ("user-analyst-a", "user-employee-a"):
        _deny_open(migrator, user)
    new_grant(migrator, "user-analyst-a")  # later modules expect exactly one live grant


def call(live: LiveReal, token: str, name: str, arguments: Any = None) -> dict[str, Any]:
    return live.call(token, name, arguments or {})


def test_a_request_is_recorded_and_only_the_owner_decides(
    live_real: LiveReal, tokens: Tokens, migrator: Engine, app_engine: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    asked = call(live_real, token, "request_access", ASK)
    assert not asked.get("isError"), asked
    request = asked["structuredContent"]
    assert (request["status"], request["grant_id"], request["minutes"]) == ("pending", None, 30)
    status = call(live_real, token, "get_access_status")["structuredContent"]
    assert status["requests"][0]["request_id"] == request["request_id"]
    assert request["request_id"] in {r.id for r in list_access_requests(migrator)}

    # The gateway's and the console's roles cannot decide one.
    for engine in (app_engine,):  # the console role has SELECT only, like this one
        with pytest.raises(sqlalchemy.exc.ProgrammingError), engine.begin() as db:
            db.execute(text("UPDATE pel.access_requests SET status = 'approved' WHERE id = :id"),
                       {"id": request["request_id"]})  # fmt: skip

    grant_id = decide_access_request(migrator, request["request_id"], True, "owner", 20)
    assert grant_id is not None
    decided = call(live_real, token, "get_access_status")["structuredContent"]["requests"][0]
    assert (decided["status"], decided["grant_id"]) == ("approved", grant_id)
    with migrator.connect() as db:
        grant = db.execute(text(
            "SELECT purpose, approved_by, expires_at - issued_at AS span FROM pel.grants "
            "WHERE id = :g"
        ), {"g": grant_id}).one()  # fmt: skip
    assert (grant.purpose, grant.approved_by) == ("financial_reporting", "pelctl:owner")
    assert grant.span.total_seconds() == 20 * 60
    with pytest.raises(ValueError, match="no pending"):
        decide_access_request(migrator, request["request_id"], False, "owner")


def test_a_denied_request_issues_nothing(
    live_real: LiveReal, tokens: Tokens, migrator: Engine
) -> None:
    token = tokens.password("pel-test-runner", "analyst-a")
    request = call(live_real, token, "request_access", ASK)["structuredContent"]
    assert decide_access_request(migrator, request["request_id"], False, "owner") is None
    decided = call(live_real, token, "get_access_status")["structuredContent"]["requests"][0]
    assert (decided["status"], decided["grant_id"]) == ("denied", None)


def test_only_a_purpose_of_ones_own_role_and_a_bounded_number(
    live_real: LiveReal, tokens: Tokens
) -> None:
    employee = tokens.password("pel-test-runner", "employee-a")
    refused = call(live_real, employee, "request_access", ASK)
    assert refused.get("isError") is True
    analyst = tokens.password("pel-test-runner", "analyst-a")
    for _ in range(MAX_PENDING):
        assert not call(live_real, analyst, "request_access", ASK).get("isError")
    full = call(live_real, analyst, "request_access", ASK)
    assert full.get("isError") is True
    assert "QUOTA_EXCEEDED" in str(full)
    control = call(live_real, analyst, "request_access", {**ASK, "reason": "a\x07b"})
    assert control.get("isError") is True


def test_an_agent_cannot_ask_for_access(live_real: LiveReal, tokens: Tokens) -> None:
    result = call(live_real, tokens.agent(), "request_access", ASK)
    assert result.get("isError") is True


def test_the_console_lists_its_tenants_requests_and_cannot_decide(
    server: Any,  # noqa: F811
    identities: dict[str, Any],
    live_real: LiveReal,
    tokens: Tokens,
    migrator: Engine,
) -> None:
    from tests.services.test_p8_console import Browser

    token = tokens.password("pel-test-runner", "analyst-a")
    request = call(live_real, token, "request_access", ASK)["structuredContent"]
    operator = Browser(server, identities, "operator-a")
    listed = operator.http.get("/api/v1/registry").json()["access_requests"]
    mine = next(r for r in listed if r["request_id"] == request["request_id"])
    assert (mine["status"], mine["reason"], mine["user_id"]) == (
        "pending", ASK["reason"], "user-analyst-a",
    )  # fmt: skip
    # No console route decides a request; the request is still pending afterwards.
    for path in (f"/api/v1/access-requests/{request['request_id']}/approve",
                 f"/api/v1/approvals/{request['request_id']}/decision"):  # fmt: skip
        assert operator.post(path, {"decision": "approved"}).status_code in {400, 404, 405}
    with migrator.connect() as db:
        status = db.execute(text("SELECT status FROM pel.access_requests WHERE id = :id"),
                            {"id": request["request_id"]}).scalar_one()  # fmt: skip
    assert status == "pending"
