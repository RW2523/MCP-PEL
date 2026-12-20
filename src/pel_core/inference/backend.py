"""The one interface the planner depends on (owner decision, 2026-12-20)."""

from __future__ import annotations

from typing import Protocol

from pel_core.inference.contracts import StructuredRequest, StructuredResult


class InferenceBackend(Protocol):
    """A local model that returns structured output.

    Implementations must run inside the Spark boundary (loopback or private network), must never
    receive a caller's credential, and must not log prompts or outputs.
    """

    @property
    def model_id(self) -> str: ...

    def generate_structured(self, request: StructuredRequest) -> StructuredResult:
        """Return a result, or raise InferenceError. Never returns partial streamed output."""
        ...
