"""Final stabilization against the real stack: the console's catalog and security screens (R35).

Admin authority only (ADR-0018): operators read definitions, limits, benchmark summaries and
incidents; data roles get 403. A recorded incident shows as a critical alert and in the list,
with codes only; ``/metrics`` counts it by kind.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text
from starlette.testclient import TestClient

from pel_core.clock import utc_now
from pel_core.console.server import ConsoleServer, build_console
from pel_core.incidents import Incidents
from pel_core.settings import Settings
from tests.services.test_p8_console import Browser

pytestmark = pytest.mark.services


@pytest.fixture(scope="module")
def server(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


def test_the_operator_reads_the_catalog_and_data_roles_do_not(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    operator = Browser(server, identities, "operator-a")
    body = operator.http.get("/api/v1/catalog").json()
    names = {t["name"] for t in body["tools"]}
    assert {"compute_privately", "generate_text", "run_workflow", "ask"} <= names
    assert {t["name"] for t in body["tools"] if t["open_world"]} == {
        "read_news_feeds", "send_agent_notification", "propose_meeting_times", "run_workflow",
        "schedule_task"}  # fmt: skip
    assert body["workflows"]
    assert body["agents"]
    assert list(body["labels"]) == ["L0", "L1", "L2", "L3", "L4"]
    assert body["sandbox"]["agent_sandbox"] == "openshell"  # the stronger default, never switched
    assert body["sandbox"]["step_limits"]["ollama"]["memory_mib"] > 0
    text = json.dumps(body["settings"])
    for secret in ("secret", "token", "password", "http", "/home"):
        assert secret not in text
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.http.get("/api/v1/catalog").status_code == 403
    assert analyst.http.get("/api/v1/incidents").status_code == 403


def test_an_incident_is_a_critical_alert_listed_with_codes_only(
    server: ConsoleServer, identities: dict[str, Any], app_engine: Engine
) -> None:
    made = Incidents(app_engine, utc_now).record("confinement_failed", "step_not_confined",
                                                 capability="generate_text")  # fmt: skip
    operator = Browser(server, identities, "operator-a")
    listed = operator.http.get("/api/v1/incidents").json()["incidents"]
    mine = next(i for i in listed if i["id"] == made)
    assert (mine["kind"], mine["reason"], mine["capability"]) == (
        "confinement_failed", "step_not_confined", "generate_text")  # fmt: skip
    alerts = operator.http.get("/api/v1/alerts").json()["alerts"]
    critical = [a for a in alerts if a["rule"] == "security_incident"]
    assert critical
    assert all(a["severity"] == "critical" for a in critical)
    metrics = TestClient(server.app, base_url="http://127.0.0.1:8766").get("/metrics").text
    assert 'pel_security_incidents_last_day{kind="confinement_failed"}' in metrics


def test_an_operator_sees_only_their_own_tenants_incidents(
    server: ConsoleServer, identities: dict[str, Any], app_engine: Engine, migrator: Engine
) -> None:
    """Remediation S3: like every other console view, the incident list and the alert built from
    it are scoped to the operator's tenant (ADR-0018); incidents with no tenant (the machine's
    own) are shown to every operator."""
    record = Incidents(app_engine, utc_now).record
    own = record("confinement_failed", "step_not_confined", tenant_id="tenant-synth-a")
    other = record("egress_refused", "unknown_destination", tenant_id="tenant-synth-b")
    machine = record("confinement_failed", "step_not_confined")
    operator = Browser(server, identities, "operator-a")
    listed = {i["id"]: i for i in operator.http.get("/api/v1/incidents").json()["incidents"]}
    assert own in listed
    assert machine in listed
    assert other not in listed
    assert {i["tenant_id"] for i in listed.values()} <= {"tenant-synth-a", None}
    with migrator.begin() as db:  # only the other tenant's incident left in the last day
        db.execute(text("UPDATE pel.security_incidents SET at = at - interval '2 days' "
                        "WHERE tenant_id IS DISTINCT FROM 'tenant-synth-b'"))  # fmt: skip
    alerts = operator.http.get("/api/v1/alerts").json()["alerts"]
    assert not [a for a in alerts if a["rule"] == "security_incident"]
