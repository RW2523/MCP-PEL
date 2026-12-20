"""A scripted backend for tests and for exercising PEL-Bench without a model. Not a model."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pel_core.inference.contracts import StructuredRequest, StructuredResult

Script = Callable[[StructuredRequest], dict[str, Any] | None]
"""Maps a request to the JSON object the 'model' returns (None: invalid output)."""


class ScriptedBackend:
    def __init__(self, script: Script, model_id: str = "scripted-mock") -> None:
        self._script = script
        self._model_id = model_id

    @property
    def model_id(self) -> str:
        return self._model_id

    def generate_structured(self, request: StructuredRequest) -> StructuredResult:
        return StructuredResult(
            content=self._script(request), model_id=self._model_id, latency_seconds=0.0
        )
