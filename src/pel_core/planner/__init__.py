"""Planning: the model proposes, deterministic code disposes."""

from __future__ import annotations

from collections.abc import Iterable

from pel_core.inference import InferenceBackend, InferenceError
from pel_core.planner.contracts import Intent, PlanProposal, PlanStep, proposal_schema
from pel_core.planner.prompt import planning_request
from pel_core.planner.validate import PlanOutcome, Rejection, ValidatedStep, validate_proposal
from pel_core.runtime.aggregate import AggregateRequest
from pel_core.schemas import CapabilityDefinition, Contract


class _NoArguments(Contract):
    pass


INPUT_MODELS: dict[str, type[Contract]] = {
    "compute_privately": AggregateRequest,
    "list_capabilities": _NoArguments,
}


def propose(
    backend: InferenceBackend, user_request: str, visible: Iterable[CapabilityDefinition]
) -> PlanOutcome:
    """Ask the model for a plan over the caller's visible capabilities and validate it."""
    capabilities = tuple(visible)
    try:
        result = backend.generate_structured(planning_request(user_request, capabilities))
    except InferenceError:
        return PlanOutcome(None, (), Rejection.NOT_A_PROPOSAL)
    return validate_proposal(
        result.content, visible={c.name for c in capabilities}, input_models=INPUT_MODELS
    )


__all__ = [
    "INPUT_MODELS",
    "Intent",
    "PlanOutcome",
    "PlanProposal",
    "PlanStep",
    "Rejection",
    "ValidatedStep",
    "planning_request",
    "proposal_schema",
    "propose",
    "validate_proposal",
]
