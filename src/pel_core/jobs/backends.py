"""``benchmark_model`` and ``evaluate_model`` jobs (F2, ADR-0034): the fixed synthetic suites of
``pel_core.inference.suites`` run on one local backend, through its adapter, as MCP-PEL serves it
(each call a confined step under the job's grant). The caller names the backend from the reviewed
list; nothing else is theirs: the prompts, sizes and scoring are fixed here, so the result is
numbers about the backend and never about anyone's data.

The handler holds a lifecycle lease for the whole run (the backend may need a cold start, which
the result does not count). Numbers through confined steps include each step's start-up, so they
are what a caller sees; ``tools/measure_backends.py`` measures the bare servers for selection.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.lifecycle import LifecycleManager, NotReady
from pel_core.inference import (
    InferenceError,
    StructuredRequest,
    StructuredResult,
    TextRequest,
    TextResult,
)
from pel_core.inference.backends import TEXT_BACKENDS, Backend, backend
from pel_core.inference.suites import SUITE_VERSION, benchmark, evaluate
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.inference import RETRY_LATER
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed
from pel_core.schemas.errors import ErrorCode

BENCHMARK_MODEL = "benchmark_model"
EVALUATE_MODEL = "evaluate_model"
SUITE_BACKENDS = tuple(sorted(TEXT_BACKENDS))
"""The backends the suites may run on: the ones ``generate_text`` may use."""


class _Calls:
    """A backend's text and structured calls as the suites take them, through its adapter."""

    def __init__(
        self,
        lifecycle: LifecycleManager,
        chosen: Backend,
        grant: SignedGrant,
        should_cancel: Callable[[], bool],
    ) -> None:
        self._adapter = lifecycle.adapter(chosen.application)
        self._backend = chosen
        self._grant = grant
        self._cancel = should_cancel

    def _run(self, operation: str, parameters: Mapping[str, Any]) -> dict[str, Any]:
        if self._cancel():
            raise AdapterCanceled
        try:
            output = self._adapter.execute(
                operation, parameters, self._grant, should_cancel=self._cancel
            ).output
        except AdapterRefused:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
        return dict(output)

    def _ollama(self, request: TextRequest | StructuredRequest) -> dict[str, Any]:
        tokens = request.max_output_tokens
        parameters: dict[str, Any] = {
            "model": self._backend.served_model,
            "messages": [m.model_dump() for m in request.messages],
            "max_tokens": min(tokens, 4096),
            "temperature": request.temperature,
            "think": False,
        }
        if isinstance(request, StructuredRequest):
            parameters["format"] = request.output_schema
        return self._run("ollama.chat", parameters)

    def text(self, request: TextRequest) -> TextResult:
        if self._backend.text_operation == "ollama.chat":
            out = self._ollama(request)
            return TextResult(
                text=str(out.get("text", "")),
                model_id=self._backend.served_model,
                latency_seconds=float(out.get("latency_seconds") or 0.0),
                first_token_seconds=out.get("first_token_seconds"),
                completion_tokens=out.get("completion_tokens"),
            )
        return TextResult.model_validate(self._run("llm.chat", request.model_dump(mode="json")))

    def structured(self, request: StructuredRequest) -> StructuredResult:
        if self._backend.text_operation == "ollama.chat":
            out = self._ollama(request)
            try:
                parsed = json.loads(str(out.get("text", "")))
            except ValueError:
                parsed = None
            return StructuredResult(
                content=parsed if isinstance(parsed, dict) else None,
                model_id=self._backend.served_model,
                latency_seconds=float(out.get("latency_seconds") or 0.0),
            )
        return StructuredResult.model_validate(
            self._run("llm.structured", request.model_dump(mode="json"))
        )


class SuiteJob:
    """One suite on one backend. ``kind`` is ``benchmark`` or ``evaluate``."""

    def __init__(self, lifecycle: LifecycleManager, kind: str) -> None:
        if kind not in ("benchmark", "evaluate"):
            raise ValueError(kind)
        self._lifecycle = lifecycle
        self._kind = kind

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        if should_cancel():
            raise Canceled
        chosen = backend(str(job.request.get("backend", "")))
        if chosen is None or chosen.id not in SUITE_BACKENDS:
            raise HandlerFailed("unknown_backend")
        if not self._lifecycle.has(chosen.application):
            raise HandlerFailed("backend_not_installed")
        try:
            lease = self._lifecycle.ensure_ready(chosen.application, holder=job.id)
        except NotReady as not_ready:
            if not_ready.reason in RETRY_LATER:
                raise Deferred(f"app_{not_ready.reason}") from None
            raise HandlerFailed(f"app_{not_ready.reason}") from None
        calls = _Calls(self._lifecycle, chosen, grant, should_cancel)
        try:
            if self._kind == "benchmark":
                numbers = benchmark(calls.text, repeats=2)
            else:
                numbers = evaluate(calls.text, calls.structured)
        except AdapterCanceled:
            raise Canceled from None
        except InferenceError:
            raise HandlerFailed("backend_failed") from None
        finally:
            self._lifecycle.release(lease)
        return {
            "backend": chosen.id,
            "engine": chosen.engine,
            "model": chosen.model,
            "suite": SUITE_VERSION,
            "metrics": {k: float(v) for k, v in numbers.items()},
        }
