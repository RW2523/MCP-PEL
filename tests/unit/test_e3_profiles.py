"""E3: a profile's sandbox limits are reviewed, bounded and passed to whichever backend runs
the computation (ADR-0022)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from tests.unit.test_agent_runner import PROFILE, act, agent_job, build
from tests.unit.test_workflow_engine import GRANT

from pel_core.agents.profiles import ProfileError, parse_profile

AVAILABLE = frozenset({"compute_privately", "compare_privately"})


def raw(**extra: Any) -> dict[str, Any]:
    return {"key": "t_v1", "description": "test", "tools": ["compute"], "max_turns": 3,
            "max_seconds": 60, "compute_timeout_seconds": 10, "max_denials": 1} | extra  # fmt: skip


def test_the_memory_limit_defaults_and_is_bounded() -> None:
    assert parse_profile(raw(), AVAILABLE).compute_memory_mib == 256
    assert parse_profile(raw(compute_memory_mib=512), AVAILABLE).compute_memory_mib == 512
    for bad in (64, 2048, "512", True):
        with pytest.raises(ProfileError, match="compute_memory_mib"):
            parse_profile(raw(compute_memory_mib=bad), AVAILABLE)


def test_no_profile_can_ask_for_network_or_host_files() -> None:
    for field in ("network", "allow_hosts", "mounts", "packages"):
        with pytest.raises(ProfileError, match="unknown fields"):
            parse_profile(raw(**{field: ["anything"]}), AVAILABLE)


def test_the_runner_passes_the_profile_limit_to_the_sandbox() -> None:
    runner, _, sandbox, _ = build(
        [act("compute", {"code": "result = 1", "inputs": {}}), act(answer="Done.")],
        profile=replace(PROFILE, compute_memory_mib=384),
    )
    runner(agent_job(), lambda: False, GRANT)
    assert sandbox.memory == 384
