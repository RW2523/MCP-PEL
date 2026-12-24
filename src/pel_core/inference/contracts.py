"""Model-agnostic inference contracts. Any backend that can return a JSON object conforming to a
JSON Schema can serve as the planning model; nothing above this layer names a model."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field, JsonValue

from pel_core.schemas import Contract
from pel_core.schemas.errors import ErrorCode


class ChatMessage(Contract):
    role: Literal["system", "user"]
    content: Annotated[str, Field(min_length=1, max_length=32_000)]


class StructuredRequest(Contract):
    """Ask for one JSON object conforming to ``output_schema``."""

    messages: Annotated[tuple[ChatMessage, ...], Field(min_length=1, max_length=8)]
    output_schema: dict[str, JsonValue]
    schema_name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
    max_output_tokens: Annotated[int, Field(ge=16, le=8192)] = 1024
    temperature: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = 120.0
    thinking: bool = False
    """Let the model reason before answering (final stabilization: set per task). Off for
    planning and interpretation, where PEL-Bench measured the same safety at lower latency; on
    for a replanning round after a step failed. Backends without the switch ignore it."""


class StructuredResult(Contract):
    """What came back. ``content`` is untrusted model output until a validator has checked it."""

    model_config = Contract.model_config | {"strict": False}

    content: dict[str, Any] | None
    """Parsed JSON object, or None if the output was not a JSON object."""
    model_id: str
    latency_seconds: Annotated[float, Field(ge=0)]
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class TextRequest(Contract):
    """Ask for plain text (F2, ADR-0034): the common text operation every backend serves."""

    messages: Annotated[tuple[ChatMessage, ...], Field(min_length=1, max_length=8)]
    max_output_tokens: Annotated[int, Field(ge=1, le=8192)] = 512
    temperature: Annotated[float, Field(ge=0.0, le=1.0)] = 0.0
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = 120.0
    thinking: bool = False


class TextResult(Contract):
    """Generated text and how long it took. ``text`` is untrusted model output."""

    model_config = Contract.model_config | {"strict": False}

    text: str
    model_id: str
    latency_seconds: Annotated[float, Field(ge=0)]
    first_token_seconds: Annotated[float, Field(ge=0)] | None = None
    """Time to the first streamed content; None when nothing was streamed."""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class InferenceError(Exception):
    """The backend could not produce a result. Carries a safe code only."""

    def __init__(self, code: ErrorCode) -> None:
        super().__init__(code.value)
        self.code = code
