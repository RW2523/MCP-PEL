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

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.planner.contracts import Intent, PlanProposal
from pel_core.planner.scope import (
    CALLER_ONLY,
    MAX_HANDOFFS,
    MEASURED,
    PlannerScope,
    identifiers,
)
from pel_core.schemas import Contract

PLANNER_FORBIDDEN = CALLER_ONLY
INTENT_CAPABILITIES = MEASURED.intents


class Rejection(StrEnum):
    NOT_A_PROPOSAL = "not_a_proposal"
    UNKNOWN_CAPABILITY = "unknown_capability"
    INVALID_ARGUMENTS = "invalid_arguments"
    STEPS_WITHOUT_ACTION_INTENT = "steps_without_action_intent"
    INTENT_STEP_MISMATCH = "intent_step_mismatch"
    DUPLICATE_STEP = "duplicate_step"
    UNAVAILABLE_WITHOUT_CAUSE = "unavailable_without_cause"
    UNKNOWN_IDENTIFIER = "unknown_identifier"
    TOO_MANY_LONG_STEPS = "too_many_long_steps"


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
    scope: PlannerScope = MEASURED,
    input_schemas: Mapping[str, Mapping[str, Any]] | None = None,
    known_ids: Collection[str] = (),
) -> PlanOutcome:
    """``input_schemas``: capabilities checked against their own closed JSON input schema (the
    gateway checks the same schema again when the step runs); the planner may not set what the
    caller controls (``PLANNER_FORBIDDEN``). ``known_ids``: the ids the request itself names."""
    if not isinstance(content, Mapping):
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    try:
        proposal = PlanProposal.model_validate(dict(content))
    except (ValidationError, TypeError, ValueError):
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    if proposal.intent not in scope.intents:
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)  # never offered in this scope
    if proposal.steps and proposal.intent in (
        Intent.OUT_OF_SCOPE, Intent.NOT_PERMITTED, Intent.UNAVAILABLE_NOW
    ):  # fmt: skip
        return PlanOutcome(proposal.intent, (), Rejection.STEPS_WITHOUT_ACTION_INTENT)
    steps: list[ValidatedStep] = []
    allowed = scope.intents[proposal.intent]
    schemas = input_schemas or {}
    for step in proposal.steps:
        model = input_models.get(step.capability)
        schema = schemas.get(step.capability)
        if step.capability not in visible or (model is None and schema is None):
            return PlanOutcome(proposal.intent, (), Rejection.UNKNOWN_CAPABILITY)
        if step.capability not in allowed:
            return PlanOutcome(proposal.intent, (), Rejection.INTENT_STEP_MISMATCH)
        if model is not None:
            try:
                parsed = parse_arguments(model, step.arguments)
            except PelError:
                return PlanOutcome(proposal.intent, (), Rejection.INVALID_ARGUMENTS)
            arguments = parsed.model_dump(mode="json")
        else:
            arguments = dict(step.arguments)
            if PLANNER_FORBIDDEN & set(arguments) or not Draft202012Validator(
                dict(schema or {})
            ).is_valid(arguments):
                return PlanOutcome(proposal.intent, (), Rejection.INVALID_ARGUMENTS)
        if scope.trace_identifiers and not identifiers(arguments) <= set(known_ids):
            return PlanOutcome(proposal.intent, (), Rejection.UNKNOWN_IDENTIFIER)
        validated = ValidatedStep(step.capability, arguments)
        if validated in steps:
            return PlanOutcome(proposal.intent, (), Rejection.DUPLICATE_STEP)
        steps.append(validated)
    if sum(s.capability in scope.handoffs for s in steps) > MAX_HANDOFFS:
        return PlanOutcome(proposal.intent, (), Rejection.TOO_MANY_LONG_STEPS)
    return PlanOutcome(proposal.intent, tuple(steps), None)
