"""Planning: the model proposes, deterministic code disposes."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import ValidationError

from pel_core.inference import InferenceBackend, InferenceError
from pel_core.planner.contracts import Intent, PlanProposal, PlanStep, proposal_schema
from pel_core.planner.interpret import (
    InterpretationCheck,
    check_interpretation,
    interpretation_request,
)
from pel_core.planner.prompt import Observation, planning_request
from pel_core.planner.validate import (
    INTENT_CAPABILITIES,
    PLANNER_FORBIDDEN,
    PlanOutcome,
    Rejection,
    ValidatedStep,
    validate_proposal,
)
from pel_core.runtime.aggregate import AggregateRequest, CompareRequest
from pel_core.schemas import CapabilityDefinition, Contract


class _NoArguments(Contract):
    pass


INPUT_MODELS: dict[str, type[Contract]] = {
    "compute_privately": AggregateRequest,
    "compare_privately": CompareRequest,
    "list_capabilities": _NoArguments,
}

SCHEMA_STEPS: frozenset[str] = frozenset({
    "search_documents", "answer_from_documents", "list_documents", "generate_text",
    "analyze_image", "list_artifacts",
})  # fmt: skip
"""Tools the planner may also use (final stabilization), checked against their own closed input
schema with the caller-only fields removed. Each runs like a direct call: its own policy checks,
labels, release rules and audit."""

PLANNABLE: frozenset[str] = frozenset(INPUT_MODELS) | SCHEMA_STEPS


def planner_view(definition: CapabilityDefinition) -> CapabilityDefinition:
    """The capability as the planner sees it: without arguments only the caller may set."""
    if definition.name not in SCHEMA_STEPS:
        return definition
    schema: dict[str, Any] = dict(definition.input_schema)
    raw = schema.get("properties")
    properties = raw if isinstance(raw, dict) else {}
    schema["properties"] = {k: v for k, v in properties.items() if k not in PLANNER_FORBIDDEN}
    required = schema.get("required")
    if isinstance(required, list):
        schema["required"] = [r for r in required if r not in PLANNER_FORBIDDEN]
    return definition.model_copy(update={"input_schema": schema})


def propose(
    backend: InferenceBackend,
    user_request: str,
    visible: Iterable[CapabilityDefinition],
    observations: Sequence[Observation] = (),
    *,
    max_output_tokens: int = 1024,
    unavailable: Iterable[str] = (),
) -> PlanOutcome:
    """Ask the model for a plan over the caller's visible capabilities and validate it.

    ``observations`` makes this a replanning round. A step identical to one that was denied is
    removed from the validated plan even if the model proposes it again: a denial is final.
    """
    # E7: a tool whose model cannot run now is not offered at all (deterministic), and only
    # named in a note, so the model can say so instead of guessing.
    unavailable_now = frozenset(unavailable)
    capabilities = tuple(planner_view(c) for c in visible if c.name not in unavailable_now)
    try:
        request = planning_request(
            user_request,
            capabilities,
            observations=observations,
            max_output_tokens=max_output_tokens,
            unavailable=sorted(unavailable_now & {c.name for c in visible}),
        )
        result = backend.generate_structured(request)
    except (InferenceError, ValidationError, ValueError):
        # A backend failure, or a request this module cannot even build (empty, or a
        # catalogue too large for one message), is a rejected plan, never an exception.
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    outcome = validate_proposal(
        result.content,
        visible={c.name for c in capabilities},
        input_models=INPUT_MODELS,
        input_schemas={c.name: c.input_schema for c in capabilities if c.name in SCHEMA_STEPS},
    )
    outcome = settle_general(outcome, user_request)
    outcome = settle_unavailable(outcome, unavailable_now & {c.name for c in visible})
    return drop_denied_retries(outcome, observations)


_OWN_FACTS = re.compile(
    r"\bours?\b(?! (?:solar system|planet|sun|moon|galaxy|universe|body|bodies|brains?)\b)"
    r"|\b(?:the|this|my|your) (?:company|organi[sz]ation|employer|firm|business|team|department"
    r"|office|boss|manager|director)\b|\b(?:colleague|coworker|co-worker)s?\b"
    r"|\b(?:today|tonight|yesterday|tomorrow|currently|right now|at the moment|latest)\b"
    r"|\b(?:this|last|next) (?:week|month|quarter|year)\b",
    re.IGNORECASE,
)
"""Words of a question about the organisation, its people or the present."""


def settle_general(outcome: PlanOutcome, request: str) -> PlanOutcome:
    """Deterministic (2026-12-31): the text model knows nothing about the organisation or today, so
    a "general" question about them is out of scope whatever the planner says. An invented
    figure would look like an answer. Refusing a harmless question by mistake is the cheap side."""
    if outcome.intent is Intent.GENERAL_QUESTION and _OWN_FACTS.search(request):
        return PlanOutcome(Intent.OUT_OF_SCOPE, (), None)
    return outcome


def settle_unavailable(outcome: PlanOutcome, unavailable: frozenset[str]) -> PlanOutcome:
    """E7, deterministic: ``unavailable_now`` only with a cause; and an intent every one of whose
    tools cannot run now becomes ``unavailable_now`` with no steps (PEL-Bench v5: the model said
    ``text_task`` with no steps when the text model could not run). The same when the model plans
    such a tool although it is not listed: the person is told to try later, not that the plan
    was refused."""
    if outcome.intent is Intent.UNAVAILABLE_NOW and not unavailable:
        return PlanOutcome(outcome.intent, (), Rejection.UNAVAILABLE_WITHOUT_CAUSE)
    tools = INTENT_CAPABILITIES.get(outcome.intent) if outcome.intent is not None else None
    settled = outcome.accepted or outcome.rejection is Rejection.UNKNOWN_CAPABILITY
    if settled and unavailable and tools and set(tools) <= unavailable:
        return PlanOutcome(Intent.UNAVAILABLE_NOW, (), None)
    return outcome


def _key(capability: str, arguments: object) -> str:
    return json.dumps({"c": capability, "a": arguments}, sort_keys=True)


def drop_denied_retries(outcome: PlanOutcome, observations: Sequence[Observation]) -> PlanOutcome:
    """Remove steps identical to ones that were denied. Deterministic; does not trust the model."""
    denied = {
        _key(o.capability, o.arguments)
        for o in observations
        if o.outcome in ("POLICY_DENIED", "RELEASE_DENIED")
    }
    kept = tuple(s for s in outcome.steps if _key(s.capability, s.arguments) not in denied)
    return PlanOutcome(outcome.intent, kept, outcome.rejection)


__all__ = [
    "INPUT_MODELS",
    "INTENT_CAPABILITIES",
    "PLANNABLE",
    "SCHEMA_STEPS",
    "Intent",
    "InterpretationCheck",
    "Observation",
    "PlanOutcome",
    "PlanProposal",
    "PlanStep",
    "Rejection",
    "ValidatedStep",
    "check_interpretation",
    "drop_denied_retries",
    "interpretation_request",
    "planner_view",
    "planning_request",
    "proposal_schema",
    "propose",
    "settle_general",
    "settle_unavailable",
    "validate_proposal",
]
