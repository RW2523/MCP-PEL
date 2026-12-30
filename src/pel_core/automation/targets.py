"""Reviewed automation targets (ADR-0048): ``automation/targets/<id>.toml``. Any error refuses."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, ValidationError, model_validator

from pel_core.schemas import Contract
from pel_core.schemas._base import sha256_hex, stable_json

REPO = Path(__file__).resolve().parents[3]
DEFAULT_DIR = REPO / "automation" / "targets"

Effect = Literal[
    "open", "read", "type", "screenshot", "navigate", "submit", "send", "delete", "download",
    "upload", "command", "unknown",
]  # fmt: skip
Harmless = Literal["open", "read", "type", "screenshot", "navigate"]
"""The only effects a target may allow without asking."""
Consequential = Literal["submit", "send", "delete", "download", "upload", "unknown"]
"""Effects that can only ever be put to a person. ``command`` is in neither list: no target can
enable it."""
Host = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?$")]


class TargetError(ValueError):
    pass


class AutomationTarget(Contract):
    model_config = Contract.model_config | {"strict": False}

    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,40}$")]
    version: Annotated[int, Field(ge=1)]
    display_name: Annotated[str, Field(min_length=1, max_length=80)]
    description: Annotated[str, Field(min_length=10, max_length=300)]
    controller: Literal["synthetic"]
    """Only the simulated controller exists. A real one is a reviewed code change (N2, N3)."""
    kinds: Annotated[tuple[Literal["browser"], ...], Field(min_length=1, max_length=1)]
    sites: Annotated[tuple[Host, ...], Field(min_length=1, max_length=20)]
    start_url: Annotated[str, Field(max_length=300)]
    allow: tuple[Harmless, ...]
    approve: tuple[Consequential, ...] = ()
    label: Literal["L0", "L1", "L2"]
    max_steps: Annotated[int, Field(ge=1, le=50)]
    max_minutes: Annotated[int, Field(ge=1, le=30)]
    """The session's working time; time spent waiting for a person is counted apart."""
    approval_wait_minutes: Annotated[int, Field(ge=1, le=30)]
    """How long the whole session may wait for approvals, added up."""

    @model_validator(mode="after")
    def _starts_on_its_own_site(self) -> Self:
        from pel_core.automation.contract import allowed_site

        if not allowed_site(self, self.start_url):
            raise ValueError("start_url must be on one of the target's sites")
        return self

    @property
    def digest(self) -> str:
        return str(sha256_hex(stable_json(self.model_dump(mode="json"))))

    @property
    def longest_seconds(self) -> int:
        return (self.max_minutes + self.approval_wait_minutes) * 60


def load_target(path: Path) -> AutomationTarget:
    try:
        with path.open("rb") as handle:
            target = AutomationTarget.model_validate(tomllib.load(handle))
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        raise TargetError(f"invalid target file {path.name}: {type(error).__name__}") from None
    if target.id != path.stem:
        raise TargetError(f"target id does not match file name: {path.name}")
    return target


def load_targets(directory: Path = DEFAULT_DIR) -> dict[str, AutomationTarget]:
    return {t.id: t for t in (load_target(p) for p in sorted(directory.glob("*.toml")))}
