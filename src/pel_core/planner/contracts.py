"""What the planning model is asked to produce. Its output is untrusted input."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any

from pydantic import Field

from pel_core.schemas import Contract

MAX_STEPS = 6


class Intent(StrEnum):
    """Intent classification. The model's label decides nothing on its own."""

    PRIVATE_AGGREGATE = "private_aggregate"
    CAPABILITY_QUESTION = "capability_question"
    DOCUMENT_QUESTION = "document_question"
    TEXT_TASK = "text_task"
    IMAGE_QUESTION = "image_question"
    GENERAL_QUESTION = "general_question"
    """What anyone could look up: the text model answers, unchecked. Never a fact about the
    organisation or today: ``settle_general`` turns those into ``out_of_scope``."""
    OUT_OF_SCOPE = "out_of_scope"
    NOT_PERMITTED = "not_permitted"
    UNAVAILABLE_NOW = "unavailable_now"
    """E7 (resource pressure): the request needs only tools that cannot run on the Spark right
    now. Accepted only when the gateway itself listed something as unavailable."""


class PlanStep(Contract):
    model_config = Contract.model_config | {"strict": False}

    capability: Annotated[str, Field(max_length=64)]
    arguments: dict[str, Any]


class PlanProposal(Contract):
    model_config = Contract.model_config | {"strict": False}

    intent: Intent
    steps: Annotated[list[PlanStep], Field(max_length=MAX_STEPS)]


def proposal_schema() -> dict[str, Any]:
    """The JSON Schema given to the model for guided decoding. Kept flat and closed."""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["intent", "steps"],
        "properties": {
            "intent": {"type": "string", "enum": [i.value for i in Intent]},
            "steps": {
                "type": "array",
                "maxItems": MAX_STEPS,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["capability", "arguments"],
                    "properties": {
                        "capability": {"type": "string", "maxLength": 64},
                        "arguments": {"type": "object"},
                    },
                },
            },
        },
    }
