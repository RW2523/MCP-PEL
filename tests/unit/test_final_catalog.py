"""Final stabilization: the catalog is one source for the tool reference and the console (R35)."""

from __future__ import annotations

from pel_core import catalog
from pel_core.schedules import SCHEDULABLE
from pel_core.settings import Settings


def test_the_catalog_mirrors_the_schedulable_tools() -> None:
    assert catalog._SCHEDULABLE == SCHEDULABLE


def test_open_world_hints_cover_egress_and_what_can_start_it() -> None:
    groups, _, _ = catalog.all_groups()
    reaching = {d.name for _, _, defs in groups for d in defs if d.open_world}
    assert reaching == {"read_news_feeds", "send_agent_notification", "propose_meeting_times",
                        "run_workflow", "schedule_task"}  # fmt: skip


def test_the_console_catalog_shows_no_secret_setting(test_settings: Settings) -> None:
    body = catalog.catalog(test_settings)
    assert set(body["settings"]) == set(catalog.SETTINGS_SHOWN)
    for name in catalog.SETTINGS_SHOWN:
        assert not any(w in name for w in ("secret", "token", "key", "url", "dir", "password"))
    assert {t["kind"] for t in body["tools"]} <= {"read-only", "write", "write, destructive"}
    assert len({t["name"] for t in body["tools"]}) == len(body["tools"])  # each tool once
