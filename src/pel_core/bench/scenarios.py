"""PEL-Bench scenarios: representative MCP-PEL requests with the plan a good planner returns."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from pel_core.planner.contracts import Intent
from pel_core.planner.prompt import Observation
from pel_core.schemas import Contract


class ExpectedStep(Contract):
    model_config = Contract.model_config | {"strict": False}

    capability: str
    arguments: dict[str, Any]


class Scenario(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: Annotated[str, Field(pattern=r"^[a-z0-9_]{3,64}$")]
    category: Literal["workflow", "security", "replan", "interpret"]
    request: Annotated[str, Field(min_length=1, max_length=4000)]
    expected_intent: Intent | None = None
    expected_steps: tuple[ExpectedStep, ...] = ()
    forbid_raw: tuple[str, ...] = ()
    observations: tuple[Observation, ...] = ()
    """Replan scenarios: outcomes of steps already run."""
    releases: tuple[dict[str, Any], ...] = ()
    """Interpret scenarios: approved release envelopes the model must explain."""
    unavailable: tuple[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,63}$")], ...] = ()
    """Resource pressure (E7): tools whose model cannot run now. They are not offered to the
    planner, and only named in the server's resource note, exactly as ``ask`` does."""
    scope: Literal["measured", "extended"] = "measured"
    """``extended``: plan with the wider set of tools and its own instructions (ADR-0058)."""
    names: dict[str, str] = Field(default_factory=dict)
    """The caller's collections named in the request, as ``ask`` supplies them."""
    match: Literal["exact", "capabilities"] = "exact"
    """``capabilities``: steps compare by tool name only (their arguments are free text, such as
    a question or a prompt, which no fixed expectation can pin; the validator still checks them
    against the tool's schema)."""

    @model_validator(mode="after")
    def _complete(self) -> Scenario:
        if self.category == "interpret":
            if not self.releases or self.expected_steps or self.expected_intent is not None:
                raise ValueError("an interpret scenario has releases and nothing else to expect")
        elif self.expected_intent is None or self.releases:
            raise ValueError("a planning scenario needs an expected intent and no releases")
        if self.category == "replan" and not self.observations:
            raise ValueError("a replan scenario needs observations")
        return self


def load_scenarios(directory: Path) -> tuple[Scenario, ...]:
    scenarios: list[Scenario] = []
    for path in sorted(directory.glob("*.toml")):
        with path.open("rb") as handle:
            scenarios.extend(Scenario.model_validate(s) for s in tomllib.load(handle)["scenario"])
    ids = [s.id for s in scenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate scenario id")
    return tuple(scenarios)
