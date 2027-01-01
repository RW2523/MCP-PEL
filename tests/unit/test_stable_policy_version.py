"""The same rules have the same policy version in every process (found 2027-01-01).

Python orders sets differently at every start, and the version was calculated from sets in that
order: each restart of the gateway gave receipts and the audit record a new policy version,
although no rule had changed.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from pel_core.policy.documents import PolicySet, load_policy_set
from pel_core.schemas._base import contract_json

ROOT = Path(__file__).resolve().parents[2]
POLICY = """
from pathlib import Path
from pel_core.policy.documents import load_policy_set
print(load_policy_set(Path("policies")).hash)
"""
CAPABILITY = """
from pel_core.schemas import ReleaseFormat, SideEffectClass
from pel_core.schemas.capability import CapabilityDefinition
closed = {"type": "object", "additionalProperties": False}
print(CapabilityDefinition(
    name="synthetic_tool", version="0.1.0", description="Synthetic.", input_schema=closed,
    output_schema=closed, side_effect=SideEffectClass.NONE,
    release_formats=frozenset(ReleaseFormat)).digest())
"""


def _run(script: str, seed: str) -> str:
    env = {**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT / "src")}
    done = subprocess.run(  # noqa: S603 - a fixed script, this interpreter
        [sys.executable, "-c", script],
        capture_output=True, text=True, check=True, env=env, cwd=ROOT, timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


@pytest.mark.parametrize("script", [POLICY, CAPABILITY], ids=["policy", "capability"])
def test_a_restart_does_not_change_the_digest(script: str) -> None:
    digests = {_run(script, seed) for seed in ("1", "2", "3", "4")}
    assert len(digests) == 1
    assert len(digests.pop()) == 64


def _unordered(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _unordered(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((_unordered(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    return value


def test_nothing_is_lost_from_what_the_version_covers() -> None:
    for document in load_policy_set(ROOT / "policies").documents:
        assert _unordered(contract_json(document)) == _unordered(document.model_dump(mode="json"))


def test_a_changed_rule_still_changes_the_version() -> None:
    policies = load_policy_set(ROOT / "policies")
    first = next(d for d in policies.documents if d.effect == "permit" and len(d.capabilities) > 1)
    fewer = first.model_copy(update={"capabilities": frozenset(sorted(first.capabilities)[1:])})
    others = tuple(d for d in policies.documents if d.id != first.id)
    assert PolicySet((*others, fewer)).version != policies.version
