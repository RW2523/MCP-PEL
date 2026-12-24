"""Model-agnostic inference. The planner depends on ``InferenceBackend`` only."""

from pel_core.inference.backend import InferenceBackend
from pel_core.inference.contracts import (
    ChatMessage,
    InferenceError,
    StructuredRequest,
    StructuredResult,
    TextRequest,
    TextResult,
)

__all__ = [
    "ChatMessage",
    "InferenceBackend",
    "InferenceError",
    "StructuredRequest",
    "StructuredResult",
    "TextRequest",
    "TextResult",
]
