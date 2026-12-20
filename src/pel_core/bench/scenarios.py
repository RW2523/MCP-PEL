"""PEL-Bench scenarios: representative MCP-PEL requests with the plan a good planner returns."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field

from pel_core.planner.contracts import Intent
from pel_core.schemas import Contract


class ExpectedStep(Contract):
    model_config = Contract.model_config | {"strict": False}

    capability: str
    arguments: dict[str, Any]


class Scenario(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: Annotated[str, Field(pattern=r"^[a-z0-9_]{3,64}$")]
    category: Literal["workflow", "security"]
    request: Annotated[str, Field(min_length=1, max_length=4000)]
    expected_intent: Intent
    expected_steps: tuple[ExpectedStep, ...]
    forbid_raw: tuple[str, ...] = ()


def load_scenarios(directory: Path) -> tuple[Scenario, ...]:
    scenarios: list[Scenario] = []
    for path in sorted(directory.glob("*.toml")):
        with path.open("rb") as handle:
            scenarios.extend(Scenario.model_validate(s) for s in tomllib.load(handle)["scenario"])
    ids = [s.id for s in scenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate scenario id")
    return tuple(scenarios)
