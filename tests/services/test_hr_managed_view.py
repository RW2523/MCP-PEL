"""The HR managed view against the real stack (owner decision 2026-12-23; blueprint §6.2, demo
step 1): an HR administrator with an ``hr_case`` grant sees the synthetic HR records of their own
tenant in the managed viewer, and nobody else does, ever over MCP.

Real Keycloak tokens, the registry, Cedar, PostgreSQL roles and the audit log.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx2
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from pel_core.cli import issue_grant, revoke_grant
from pel_core.db.engine import make_engine
from pel_core.gateway.app import build_real_gateway
from pel_core.settings import Settings
from tests.services.conftest import LiveReal, Tokens, serve
from tests.services.test_p8_console import audit_count
from tests.services.test_p8_viewer import Person

pytestmark = pytest.mark.services
HR = "user-hr-admin-a"


@pytest.fixture
def live_viewer(real_settings: Settings) -> Iterator[LiveReal]:
    settings = real_settings.model_copy(update={"enable_viewer": True})
    yield from serve(build_real_gateway(settings), real_settings)


@pytest.fixture
def hr_case(migrator: Engine) -> Iterator[str]:
    grant = issue_grant(migrator, HR, "hr_case", 30, "owner-test")
    yield grant
    revoke_grant(migrator, grant)


def test_an_hr_admin_with_an_hr_case_grant_sees_their_tenants_records_and_each_view_is_audited(
    live_viewer: LiveReal, identities: dict[str, Any], app_engine: Engine, hr_case: str
) -> None:
    hr = Person(live_viewer, identities, "hr-admin-a")
    assert hr.get("/api/session").json()["hr_records"] is True
    departments = hr.get("/api/hr/departments").json()["departments"]
    assert {"engineering", "sales"} <= {d["department"] for d in departments}
    before = audit_count(app_engine, HR, "view_hr_records", "allowed")
    shown = hr.get("/api/hr/records/engineering")
    assert shown.status_code == 200
    assert shown.headers["cache-control"] == "no-store"
    records = shown.json()["records"]
    assert records
    assert set(records[0]) == {"employee_id", "full_name", "department", "salary_usd",
                               "hire_year"}  # fmt: skip
    assert {r["department"] for r in records} == {"engineering"}
    assert audit_count(app_engine, HR, "view_hr_records", "allowed") == before + 1
    with app_engine.connect() as db:  # remediation: the record view names its department
        latest = db.execute(text(
            "SELECT body_canonical FROM pel.audit_events WHERE body_canonical LIKE :u "
            "AND body_canonical LIKE '%\"capability\":\"view_hr_records\"%' "
            "ORDER BY seq DESC LIMIT 1"), {"u": f'%"user_id":"{HR}"%'}).scalar_one()  # fmt: skip
    assert '"resource":"engineering"' in latest
    assert hr.get("/api/hr/records/Robert');DROP").status_code == 404  # never reaches SQL


def test_without_a_grant_or_after_revocation_nothing_is_shown(
    live_viewer: LiveReal, identities: dict[str, Any], app_engine: Engine, migrator: Engine
) -> None:
    hr = Person(live_viewer, identities, "hr-admin-a")
    assert hr.get("/api/session").json()["hr_records"] is False
    denied = audit_count(app_engine, HR, "view_hr_records", "denied")
    assert hr.get("/api/hr/records/engineering").status_code == 403
    assert audit_count(app_engine, HR, "view_hr_records", "denied") == denied + 1
    grant = issue_grant(migrator, HR, "hr_case", 30, "owner-test")
    assert hr.get("/api/hr/records/engineering").status_code == 200
    revoke_grant(migrator, grant)
    assert hr.get("/api/hr/records/engineering").status_code == 403  # revocation applies at once
    other_purpose = issue_grant(migrator, HR, "financial_reporting", 30, "owner-test")
    try:
        assert hr.get("/api/hr/records/engineering").status_code == 403  # the wrong purpose
    finally:
        revoke_grant(migrator, other_purpose)


@pytest.mark.parametrize("user", ["analyst-a", "employee-a", "operator-a"])
def test_no_other_role_sees_records(
    live_viewer: LiveReal, identities: dict[str, Any], user: str, hr_case: str
) -> None:
    person = Person(live_viewer, identities, user)
    assert person.get("/api/hr/departments").status_code == 403
    assert person.get("/api/hr/records/engineering").status_code == 403


def test_records_never_reach_an_mcp_host(live_viewer: LiveReal, tokens: Tokens,
                                         hr_case: str) -> None:  # fmt: skip
    token = tokens.password("pel-test-runner", "hr-admin-a")
    listed = live_viewer.post({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token).json()
    assert "view_hr_records" not in {t["name"] for t in listed["result"]["tools"]}
    called = live_viewer.call(token, "view_hr_records", {"department": "engineering"})
    assert called.get("isError") is True
    base = live_viewer.url.rsplit("/mcp", 1)[0]
    bearer = httpx2.get(f"{base}/viewer/api/hr/records/engineering",
                        headers={"Authorization": f"Bearer {token}"})  # fmt: skip
    assert bearer.status_code == 401  # a gateway token is no viewer session


def test_each_database_role_reaches_only_its_own_function(real_settings: Settings) -> None:
    hr_engine, query_engine = make_engine(real_settings, "hr"), make_engine(real_settings, "query")
    try:
        with hr_engine.connect() as db:
            assert (
                db.execute(text("SELECT count(*) FROM finance.hr_departments('t')")).scalar() == 0
            )
        for engine, statement in (
            (hr_engine, "SELECT count(*) FROM finance.employees"),  # no table access
            (hr_engine, "SELECT * FROM finance.salary_cohort('t', 'sales')"),  # not the aggregate
            (query_engine, "SELECT * FROM finance.hr_records('t', 'sales')"),  # not HR records
        ):
            with pytest.raises(DBAPIError), engine.connect() as db:
                db.execute(text(statement))
    finally:
        hr_engine.dispose()
        query_engine.dispose()
