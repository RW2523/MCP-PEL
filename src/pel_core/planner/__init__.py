"""Planning: the model proposes, deterministic code disposes."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence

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


def propose(
    backend: InferenceBackend,
    user_request: str,
    visible: Iterable[CapabilityDefinition],
    observations: Sequence[Observation] = (),
    *,
    max_output_tokens: int = 1024,
) -> PlanOutcome:
    """Ask the model for a plan over the caller's visible capabilities and validate it.

    ``observations`` makes this a replanning round. A step identical to one that was denied is
    removed from the validated plan even if the model proposes it again: a denial is final.
    """
    capabilities = tuple(visible)
    try:
        request = planning_request(
            user_request,
            capabilities,
            observations=observations,
            max_output_tokens=max_output_tokens,
        )
        result = backend.generate_structured(request)
    except (InferenceError, ValidationError, ValueError):
        # A backend failure, or a request this module cannot even build (empty, or a
        # catalogue too large for one message), is a rejected plan, never an exception.
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    outcome = validate_proposal(
        result.content, visible={c.name for c in capabilities}, input_models=INPUT_MODELS
    )
    return drop_denied_retries(outcome, observations)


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
    "planning_request",
    "proposal_schema",
    "propose",
    "validate_proposal",
]
