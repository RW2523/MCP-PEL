"""E1.2 against the real stack: system state, alerts and metrics in the operator console.

Admin authority only (ADR-0018, ADR-0020): operators see measured state; data roles get 403;
metrics carry no person, tenant or payload.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine
from starlette.testclient import TestClient

from pel_core.artifacts import ArtifactStore
from pel_core.clock import utc_now
from pel_core.console.server import ConsoleServer, build_console
from pel_core.settings import Settings
from pel_core.system import Reading, SystemProbe
from tests.services.test_p3_artifacts import who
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
    # No identifier or content: reason codes such as grant_no_longer_valid are fine, a grant id
    # (grant-<hex>), a person or a tenant is not.
    for forbidden in ("tenant", "user-", "analyst", "grant-", "salary", "token"):
        assert forbidden not in metrics.text


class FullDiskProbe(SystemProbe):
    """A real probe whose disk reading is replaced: a drill for the disk alert."""

    def storage(self) -> dict[str, Reading]:
        return {"filesystem_total": Reading(1_000_000, "MiB", "drill"),
                "filesystem_available": Reading(20_000, "MiB", "drill")}  # fmt: skip


def test_a_full_disk_drill_raises_a_critical_alert(
    server: ConsoleServer, identities: dict[str, Any]
) -> None:
    original = server.console.probe
    server.console.probe = FullDiskProbe(folders={})
    server.console._snapshot = None
    try:
        operator = Browser(server, identities, "operator-a")
        found = operator.http.get("/api/v1/alerts").json()["alerts"]
        disk = next(a for a in found if a["rule"] == "disk_space")
        assert (disk["severity"], disk["value"]) == ("critical", 2.0)
        metrics = TestClient(server.app, base_url="http://127.0.0.1:8766").get("/metrics").text
        assert 'pel_alerts{severity="critical"}' in metrics
    finally:
        server.console.probe = original
        server.console._snapshot = None


def test_a_canary_in_private_data_reaches_no_view_or_metric(
    server: ConsoleServer, identities: dict[str, Any], app_engine: Engine, tmp_path: Path
) -> None:
    """Private content stored by a person never shows in what operators or scrapers see."""
    canary = f"CANARY-{secrets.token_hex(8)}"
    store = ArtifactStore(app_engine, tmp_path / "canary", utc_now)
    store.put(who(), f"salary note {canary}".encode(), media_type="text/plain", label="L3",
              ttl=timedelta(minutes=10))  # fmt: skip
    server.console._snapshot = None
    operator = Browser(server, identities, "operator-a")
    seen = [operator.http.get(p).text for p in
            ("/api/v1/system", "/api/v1/alerts", "/api/v1/commands", "/api/v1/status")]  # fmt: skip
    seen.append(TestClient(server.app, base_url="http://127.0.0.1:8766").get("/metrics").text)
    for body in seen:
        assert canary not in body
        assert "salary note" not in body
    assert who().user_id not in seen[-1]  # metrics name no person
