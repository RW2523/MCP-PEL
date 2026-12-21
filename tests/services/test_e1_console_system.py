"""E1.2 against the real stack: system state, alerts and metrics in the operator console.

Admin authority only (ADR-0018, ADR-0020): operators see measured state; data roles get 403;
metrics carry no person, tenant or payload.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

from pel_core.console.server import ConsoleServer, build_console
from pel_core.settings import Settings
from pel_core.system import Reading, SystemProbe
from tests.services.test_p8_console import Browser

pytestmark = pytest.mark.services


@pytest.fixture(scope="module")
def server(real_settings: Settings) -> Iterator[ConsoleServer]:
    built = build_console(real_settings, static_dir=None)
    yield built
    built.close()


class PressuredProbe(SystemProbe):
    """A real probe whose memory reading is replaced: a drill for the memory alert."""

    def memory(self) -> dict[str, Reading]:
        return {"total": Reading(124_000, "MiB", "drill"),
                "available": Reading(4_000, "MiB", "drill")}  # fmt: skip


def test_the_operator_sees_measured_system_state(
    server: ConsoleServer,
    identities: dict[str, Any],
) -> None:
    operator = Browser(server, identities, "operator-a")
    body = operator.http.get("/api/v1/system").json()
    assert body["memory"]["total"]["unit"] == "MiB"
    assert body["memory"]["total"]["available"] is True
    assert "measured_at" in body
    assert isinstance(body["mcp_pel"]["reserved_mib"], int)
    for reading in body["gpu"].values():  # measured, or unavailable with a reason
        assert reading["available"] or reading["note"]
    alerts = operator.http.get("/api/v1/alerts").json()
    assert isinstance(alerts["alerts"], list)


def test_a_memory_pressure_drill_raises_a_critical_alert(
    server: ConsoleServer,
    identities: dict[str, Any],
) -> None:
    original = server.console.probe
    server.console.probe = PressuredProbe(folders={})
    server.console._snapshot = None
    try:
        operator = Browser(server, identities, "operator-a")
        found = operator.http.get("/api/v1/alerts").json()["alerts"]
        assert {"rule": "memory_pressure", "severity": "critical"}.items() <= next(
            a for a in found if a["rule"] == "memory_pressure"
        ).items()
    finally:
        server.console.probe = original
        server.console._snapshot = None


def test_data_roles_get_nothing_and_metrics_hold_no_people(
    server: ConsoleServer,
    identities: dict[str, Any],
) -> None:
    analyst = Browser(server, identities, "analyst-a")
    assert analyst.http.get("/api/v1/system").status_code == 403
    assert analyst.http.get("/api/v1/alerts").status_code == 403
    metrics = TestClient(server.app, base_url="http://127.0.0.1:8766").get("/metrics")
    assert metrics.status_code == 200
    assert "pel_memory_mib" in metrics.text
    for forbidden in ("tenant", "user-", "analyst", "grant", "salary", "token"):
        assert forbidden not in metrics.text
