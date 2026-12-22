"""Reviewed agent profiles (P7): the only shapes an agent worker can take.

A profile fixes the agent's tool set, turn, time and denial budgets. It can only narrow: every
tool call is still authorized for the job's owner, exactly as a direct call. Tools are limited to
read-only data capabilities plus the sandboxed ``compute`` tool, so an agent can never start
another agent or a workflow, write or delete anything, or reach a model or application directly.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

COMPUTE = "compute"
"""The sandboxed computation tool: agent-written Python over earlier results, in OpenShell."""
RUN_TESTS = "run_tests"
WORKSPACE_TOOLS = frozenset(
    {"list_files", "read_file", "search_code", "write_file", "replace_in_file", "delete_file",
     RUN_TESTS}
)  # fmt: skip
"""The coder's tools (E3, ADR-0023). They act on the job's private copy of one registered
repository, never on the repository itself; only ``run_tests`` executes anything, in the sandbox."""
DATA_TOOLS = frozenset(
    {"compute_privately", "compare_privately", "list_capabilities", "search_documents", COMPUTE}
)
AGENT_TOOLS = DATA_TOOLS | WORKSPACE_TOOLS
"""Every tool a profile may list. Write, delete, agent, workflow and planner tools never appear.
A profile lists data tools or workspace tools, never both: private data never meets code that
could carry it into a diff."""
MAX_TURNS = 12
MAX_CODING_TURNS = 24
"""A coder reads and edits several files and runs tests between edits, so it gets more turns."""
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,40}$")
_FIELDS = frozenset(
    {"key", "description", "tools", "max_turns", "max_seconds", "compute_timeout_seconds",
     "max_denials", "compute_memory_mib"}
)  # fmt: skip


class ProfileError(ValueError):
    pass


@dataclass(frozen=True)
class AgentProfile:
    key: str
    description: str
    tools: tuple[str, ...]
    max_turns: int
    max_seconds: int
    compute_timeout_seconds: int
    max_denials: int
    digest: str
    compute_memory_mib: int = 256
    """Memory for each sandboxed computation (E3, ADR-0022); enforced by either backend."""

    @property
    def coding(self) -> bool:
        """A coder profile: it works on a copy of one registered repository (ADR-0023)."""
        return any(tool in WORKSPACE_TOOLS for tool in self.tools)


def _int(raw: Mapping[str, Any], name: str, low: int, high: int) -> int:
    value = raw.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ProfileError(f"{name} must be an integer from {low} to {high}")
    return value


def parse_profile(
    raw: Mapping[str, Any], available: frozenset[str], digest: str = ""
) -> AgentProfile:
    """A validated profile; ``digest`` is the SHA-256 of the reviewed file."""
    unknown = set(raw) - _FIELDS
    if unknown:
        raise ProfileError(f"unknown fields: {sorted(unknown)}")
    key = raw.get("key")
    if not isinstance(key, str) or not _KEY.match(key):
        raise ProfileError("key must be a short lower-case identifier")
    description = raw.get("description")
    if not isinstance(description, str) or not 0 < len(description) <= 300:
        raise ProfileError("description must be 1-300 characters")
    tools = raw.get("tools")
    if not isinstance(tools, list) or not tools or len(set(tools)) != len(tools):
        raise ProfileError("tools must be a non-empty list without repeats")
    for tool in tools:
        if tool not in AGENT_TOOLS:
            raise ProfileError(f"tool not allowed for agents: {tool!r}")
        if tool not in WORKSPACE_TOOLS and tool != COMPUTE and tool not in available:
            raise ProfileError(f"tool not registered: {tool!r}")
    coding = any(tool in WORKSPACE_TOOLS for tool in tools)
    if coding and any(tool in DATA_TOOLS for tool in tools):
        raise ProfileError("a profile lists data tools or workspace tools, not both")
    return AgentProfile(
        key=key,
        description=description,
        tools=tuple(tools),
        max_turns=_int(raw, "max_turns", 1, MAX_CODING_TURNS if coding else MAX_TURNS),
        max_seconds=_int(raw, "max_seconds", 10, 1800 if coding else 900),
        compute_timeout_seconds=_int(raw, "compute_timeout_seconds", 1, 120 if coding else 60),
        max_denials=_int(raw, "max_denials", 0, 4),
        digest=digest,
        compute_memory_mib=(
            _int(raw, "compute_memory_mib", 128, 1024) if "compute_memory_mib" in raw else 256
        ),
    )


def load_profiles(
    directory: Path, available: frozenset[str], *, skip_unavailable: bool = False
) -> dict[str, AgentProfile]:
    """Every ``*.toml`` profile in ``directory``. A profile naming a tool that is not registered
    is skipped when ``skip_unavailable`` (for example, documents switched off); any other error
    fails the load."""
    profiles: dict[str, AgentProfile] = {}
    if not directory.is_dir():
        return profiles
    for path in sorted(directory.glob("*.toml")):
        data = path.read_bytes()
        try:
            raw = tomllib.loads(data.decode())
            profile = parse_profile(raw, available, hashlib.sha256(data).hexdigest())
        except tomllib.TOMLDecodeError:
            raise ProfileError(f"{path.name}: not valid TOML") from None
        except ProfileError as error:
            if skip_unavailable and str(error).startswith("tool not registered"):
                continue
            raise ProfileError(f"{path.name}: {error}") from None
        if path.stem != profile.key:
            raise ProfileError(f"{path.name}: file name must match key {profile.key!r}")
        if profile.key in profiles:
            raise ProfileError(f"duplicate profile {profile.key!r}")
        profiles[profile.key] = profile
    return profiles
