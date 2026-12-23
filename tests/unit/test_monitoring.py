"""Monitoring (final stabilization, ADR-0030): Prometheus and Grafana, locked down.

- One scrape target, the console's /metrics on the no-egress network; nothing else.
- Every dashboard panel queries a metric MCP-PEL exports; none carries a person or a tenant.
- The profile pins both images by digest and runs them without network egress, on loopback.
- The scrape listener serves /metrics and nothing else; its address must be a private bridge.
"""

from __future__ import annotations

import json
import re
from ipaddress import IPv4Address
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML: installed with detect-secrets (dev)
from pydantic import ValidationError

from pel_core.settings import Settings
from pel_core.system import metrics

REPO = Path(__file__).resolve().parents[2]
MONITORING = REPO / "deploy" / "monitoring"


def exported() -> set[str]:
    source = Path(metrics.__file__).read_text()
    return set(re.findall(r'"(pel_[a-z_0-9]+)"', source))


def test_prometheus_scrapes_only_the_console() -> None:
    config = yaml.safe_load((MONITORING / "prometheus.yml").read_text())
    jobs = config["scrape_configs"]
    assert [j["job_name"] for j in jobs] == ["mcp-pel-console"]
    assert jobs[0]["static_configs"] == [{"targets": ["@SCRAPE@:9466"]}]
    assert "remote_write" not in config
    assert "alerting" not in config


def test_every_panel_queries_an_exported_metric_and_no_person() -> None:
    dashboard = json.loads((MONITORING / "grafana" / "dashboards" / "mcp-pel-overview.json")
                           .read_text())  # fmt: skip
    names = exported()
    titles = {p["title"] for p in dashboard["panels"]}
    for needed in ("CPU utilization", "GPU utilization", "Unified memory", "Storage",
                   "Temperature", "GPU power", "Application health", "Worker utilization",
                   "Job throughput (last hour)", "Job latency", "Reservations by holder",
                   "Security refusals (last hour)", "Service failures"):  # fmt: skip
        assert needed in titles, needed
    for panel in dashboard["panels"]:
        for target in panel["targets"]:
            metric = re.match(r"(pel_[a-z_0-9]+)", target["expr"])
            assert metric is not None, target["expr"]
            assert metric.group(1) in names, target["expr"]
            assert not re.search(
                r"user|tenant|subject|email", target["expr"] + target["legendFormat"]
            )
    source = Path(metrics.__file__).read_text()
    assert not re.search(r'"(user|tenant|user_id|tenant_id|subject)":', source)


def test_the_profile_pins_both_images_and_allows_no_egress() -> None:
    profile = (MONITORING / "monitoring.sh").read_text()
    assert re.search(r"PROM_IMAGE=prom/prometheus@sha256:[0-9a-f]{64}", profile)
    assert re.search(r"GRAF_IMAGE=grafana/grafana@sha256:[0-9a-f]{64}", profile)
    for flag in ("--network \"$NETWORK\" --dns 127.0.0.1", "-p 127.0.0.1:9090:9090",
                 "-p 127.0.0.1:3000:3000", "--read-only", "--cap-drop ALL",
                 "no-new-privileges:true", "GF_ANALYTICS_CHECK_FOR_UPDATES=false",
                 "GF_PLUGINS_PLUGIN_ADMIN_ENABLED=false", "GF_AUTH_ANONYMOUS_ENABLED=false",
                 "GF_SECURITY_ADMIN_PASSWORD__FILE"):  # fmt: skip
        assert profile.count(flag) >= 1, flag
    assert profile.count("--dns 127.0.0.1") == 2
    assert "--network host" not in profile
    assert "0.0.0.0:9090:" not in profile


def test_the_scrape_address_must_be_a_private_bridge() -> None:
    good = Settings(monitoring_scrape_address=IPv4Address("192.168.16.1"))
    assert str(good.monitoring_scrape_address) == "192.168.16.1"
    for bad in ("0.0.0.0", "127.0.0.1", "100.95.145.64", "8.8.8.8"):  # noqa: S104 - refused
        with pytest.raises(ValidationError, match="private Docker bridge"):
            Settings(monitoring_scrape_address=IPv4Address(bad))


def test_the_scrape_listener_serves_metrics_and_nothing_else() -> None:
    from starlette.testclient import TestClient

    from pel_core.console.server import metrics_app

    class FakeConsole:
        def metrics_text(self) -> str:
            return "pel_cpu_utilization_percent 1\n"

    client = TestClient(metrics_app(FakeConsole()))  # type: ignore[arg-type]
    assert client.get("/metrics").text == "pel_cpu_utilization_percent 1\n"
    for path in ("/", "/api/v1/status", "/api/v1/session", "/auth/login", "/metrics/../api"):
        assert client.get(path).status_code == 404, path
