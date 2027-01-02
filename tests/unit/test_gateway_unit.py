"""The always-on gateway's service file: known switches, and none that needs its own decision."""

from __future__ import annotations

import configparser
import re
from pathlib import Path

from pel_core.settings import PelMode, Settings

ROOT = Path(__file__).resolve().parents[2]
UNIT = ROOT / "deploy" / "systemd" / "mcp-pel-gateway.service"


def _environment() -> dict[str, str]:
    lines = re.findall(r"^Environment=(PEL_[A-Z0-9_]+)=(.*)$", UNIT.read_text(), re.MULTILINE)
    assert len(dict(lines)) == len(lines)
    return dict(lines)


def _settings() -> Settings:
    values = {k.removeprefix("PEL_").lower(): v for k, v in _environment().items()}
    return Settings.model_validate(values, strict=False)


def test_every_switch_is_a_known_setting() -> None:
    fields = set(Settings.model_fields)
    assert {k.removeprefix("PEL_").lower() for k in _environment()} <= fields


def test_what_needs_the_owners_own_decision_stays_off() -> None:
    settings = _settings()
    assert settings.mode is PelMode.REAL
    for name in (
        "enable_test_identity", "enable_mock_adapters", "enable_mock_jobs", "enable_egress",
        "enable_app_api", "enable_automation", "enable_private_apis", "enable_bridge",
        "planner_extended", "video_allow_720p",
    ):  # fmt: skip
        assert getattr(settings, name) is False, name
    assert settings.agent_sandbox == "openshell"
    assert settings.orchestrator == "standalone"
    assert settings.planner_optimizations == ""


def test_the_heat_guard_is_on_and_stops_early() -> None:
    settings = _settings()
    assert settings.heat_guard is True
    assert settings.heat_stop_c <= 85


def test_it_runs_as_the_user_without_new_privileges_and_restarts() -> None:
    unit = configparser.ConfigParser(strict=False, interpolation=None)
    unit.optionxform = str  # type: ignore[assignment,method-assign]
    unit.read(UNIT)
    service = unit["Service"]
    assert service["NoNewPrivileges"] == "yes"
    assert service["Restart"] == "on-failure"
    assert "User" not in service
    assert service["ExecStart"] == "@REPO@/.venv/bin/python -m pel_core.gateway"
    assert unit["Install"]["WantedBy"] == "default.target"


def test_the_main_model_stays_loaded_by_the_owners_decision() -> None:
    assert _settings().keep_text_model_loaded is True
    assert Settings.model_fields["keep_text_model_loaded"].default is False  # elsewhere a choice


def test_written_answers_show_as_they_are_written_by_the_owners_decision() -> None:
    assert _settings().stream_text_answers is True
    assert Settings.model_fields["stream_text_answers"].default is False  # elsewhere a choice
