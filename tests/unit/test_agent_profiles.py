"""P7 agent profiles: only read-only tools and the sandbox, bounded budgets, fail closed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from pel_core.agents.profiles import (
    AGENT_TOOLS,
    DATA_TOOLS,
    WORKSPACE_TOOLS,
    ProfileError,
    load_profiles,
    parse_profile,
)

ROOT = Path(__file__).resolve().parents[2]
AVAILABLE = frozenset({"compute_privately", "compare_privately", "search_documents",
                       "list_capabilities", "delete_document", "run_workflow", "ask"})  # fmt: skip
GOOD: dict[str, Any] = {
    "key": "analyst_v9",
    "description": "test",
    "tools": ["compute_privately", "compute"],
    "max_turns": 6,
    "max_seconds": 300,
    "compute_timeout_seconds": 20,
    "max_denials": 2,
}


def test_the_repository_profiles_load() -> None:
    profiles = load_profiles(ROOT / "agents", AVAILABLE)
    assert sorted(profiles) == ["analyst_v1", "coder_v1", "researcher_v1"]
    assert profiles["analyst_v1"].tools == ("compute_privately", "compare_privately", "compute")
    assert profiles["researcher_v1"].tools == ("search_documents", "compute")
    assert profiles["coder_v1"].coding
    assert not profiles["analyst_v1"].coding
    assert set(profiles["coder_v1"].tools) == WORKSPACE_TOOLS
    assert all(len(p.digest) == 64 for p in profiles.values())
    # Without document search, the researcher is left out and the others still load.
    without = load_profiles(
        ROOT / "agents", AVAILABLE - {"search_documents"}, skip_unavailable=True
    )
    assert sorted(without) == ["analyst_v1", "coder_v1"]


def test_agents_never_get_write_agent_workflow_or_model_tools() -> None:
    assert {
        "compute_privately", "compare_privately", "list_capabilities", "search_documents",
        "compute",
    } == DATA_TOOLS  # fmt: skip
    assert {
        "list_files", "read_file", "search_code", "write_file", "replace_in_file", "delete_file",
        "run_tests",
    } == WORKSPACE_TOOLS  # fmt: skip
    assert DATA_TOOLS | WORKSPACE_TOOLS == AGENT_TOOLS
    for tool in ("run_agent", "run_workflow", "ask", "delete_document", "index_document",
                 "store_artifact", "delete_artifact", "generate_text", "generate_image",
                 "cancel_job", "shell"):  # fmt: skip
        with pytest.raises(ProfileError, match="not allowed"):
            parse_profile({**GOOD, "tools": [tool]}, AVAILABLE | {tool})


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"max_turns": 13}, "max_turns"),
        ({"max_turns": 0}, "max_turns"),
        ({"max_seconds": True}, "max_seconds"),
        ({"compute_timeout_seconds": 61}, "compute_timeout_seconds"),
        ({"max_denials": 5}, "max_denials"),
        ({"tools": []}, "tools"),
        ({"tools": ["compute", "compute"]}, "tools"),
        ({"key": "Root"}, "key"),
        ({"description": ""}, "description"),
        ({"network": "allow"}, "unknown fields"),
    ],
)
def test_invalid_profiles_are_refused(change: dict[str, Any], message: str) -> None:
    with pytest.raises(ProfileError, match=message):
        parse_profile({**GOOD, **change}, AVAILABLE)


def test_a_profile_needing_an_unregistered_tool_is_skipped_only_when_asked(tmp_path: Path) -> None:
    (tmp_path / "analyst_v9.toml").write_text(
        'key = "analyst_v9"\ndescription = "x"\ntools = ["search_documents"]\n'
        "max_turns = 2\nmax_seconds = 60\ncompute_timeout_seconds = 5\nmax_denials = 0\n"
    )
    with pytest.raises(ProfileError, match="not registered"):
        load_profiles(tmp_path, frozenset({"compute_privately"}))
    assert load_profiles(tmp_path, frozenset({"compute_privately"}), skip_unavailable=True) == {}


def test_the_file_name_must_match_the_key(tmp_path: Path) -> None:
    (tmp_path / "other.toml").write_text((ROOT / "agents/analyst_v1.toml").read_text())
    with pytest.raises(ProfileError, match="file name"):
        load_profiles(tmp_path, AVAILABLE)


def test_broken_toml_fails_the_load(tmp_path: Path) -> None:
    (tmp_path / "x.toml").write_text("key = [")
    with pytest.raises(ProfileError, match="not valid TOML"):
        load_profiles(tmp_path, AVAILABLE)
