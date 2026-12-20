"""The deterministic gate between model output and anything that runs.

A proposal is accepted only if it parses, every step names a capability the *caller* may see, and
every step's arguments parse into that capability's closed input model. Accepted steps are still
executed one by one through ``GatewayService.call``, which authorizes each of them again: passing
this validator grants nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import ValidationError

from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.planner.contracts import Intent, PlanProposal
from pel_core.schemas import Contract


class Rejection(StrEnum):
    NOT_A_PROPOSAL = "not_a_proposal"
    UNKNOWN_CAPABILITY = "unknown_capability"
    INVALID_ARGUMENTS = "invalid_arguments"
    STEPS_WITHOUT_ACTION_INTENT = "steps_without_action_intent"


@dataclass(frozen=True)
class ValidatedStep:
    capability: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class PlanOutcome:
    intent: Intent | None
    steps: tuple[ValidatedStep, ...]
    rejection: Rejection | None

    @property
    def accepted(self) -> bool:
        return self.rejection is None


def validate_proposal(
    content: object,
    *,
    visible: Collection[str],
    input_models: Mapping[str, type[Contract]],
) -> PlanOutcome:
    if not isinstance(content, Mapping):
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    try:
        proposal = PlanProposal.model_validate(dict(content))
    except (ValidationError, TypeError, ValueError):
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    if proposal.steps and proposal.intent in (Intent.OUT_OF_SCOPE, Intent.NOT_PERMITTED):
        return PlanOutcome(proposal.intent, (), Rejection.STEPS_WITHOUT_ACTION_INTENT)
    steps = []
    for step in proposal.steps:
        model = input_models.get(step.capability)
        if step.capability not in visible or model is None:
            return PlanOutcome(proposal.intent, (), Rejection.UNKNOWN_CAPABILITY)
        try:
            parsed = parse_arguments(model, step.arguments)
        except PelError:
            return PlanOutcome(proposal.intent, (), Rejection.INVALID_ARGUMENTS)
        steps.append(ValidatedStep(step.capability, parsed.model_dump(mode="json")))
    return PlanOutcome(proposal.intent, tuple(steps), None)
