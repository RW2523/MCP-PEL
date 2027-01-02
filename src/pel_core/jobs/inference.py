"""Adapter-backed job handlers (P4.2): ``generate_text`` through MCP-PEL's own Ollama, or
(F2, ADR-0034) through the fastest measured local backend when the caller prefers speed.

The model is chosen here, never by the caller: ``quality`` (the default, and every job written
before F2) always runs Qwen4 on Ollama; ``speed`` asks ``select_text_backend``, which picks among
the registered, measured text backends that can run now, and falls back to the default. The
handler holds a lifecycle lease for the whole call (so the application is not stopped under it),
passes the verified grant to the adapter, and turns adapter outcomes into fixed codes. The
prompt and the generated text stay in this process and the job row; nothing is logged.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from pel_core.adapters import AdapterCanceled, AdapterRefused, live
from pel_core.adapters.lifecycle import LifecycleManager, NotReady
from pel_core.inference.backends import (
    BACKENDS,
    QUALITY_BACKEND,
    TEXT_BACKENDS,
    Backend,
    backend,
    load_measurements,
    select_text_backend,
)
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed

GENERATE_TEXT = "generate_text"
TEXT_APP = "ollama"
TEXT_MODEL = "qwen4:35b-a3b"
TEXT_MODEL_LABEL = "qwen4-35b-a3b"
MAX_TEXT_CHARS = 32_000

RETRY_LATER = frozenset({"backing_off", "insufficient_resources", "start_failed"})
"""NotReady reasons that may clear by themselves. Others (failed, incompatible) end the job."""


LABELS = {"ollama-qwen4": TEXT_MODEL_LABEL, "trtllm-qwen3-8b": "qwen3-8b-fp8"}
"""The model name a result carries, per backend (the result schema's ``model`` enum)."""


def text_parameters(chosen: Backend, prompt: str, max_tokens: int) -> dict[str, Any]:
    """The one generation request, in the operation each backend's adapter takes."""
    if chosen.text_operation == "ollama.chat":
        return {
            "model": chosen.served_model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "think": False,
        }
    return {
        "messages": [{"role": "user", "content": prompt}],
        "max_output_tokens": max_tokens,
        "temperature": 0.0,
        "timeout_seconds": 300.0,
    }


class GenerateText:
    def __init__(
        self,
        lifecycle: LifecycleManager,
        app_id: str = TEXT_APP,
        measurements: Mapping[str, Mapping[str, float]] | None = None,
        texts: live.LiveTexts | None = None,
    ) -> None:
        self._texts = texts
        self._lifecycle = lifecycle
        self._app = app_id
        self._measured = load_measurements() if measurements is None else measurements

    def _choose(self, preference: str, prompt_chars: int, max_tokens: int) -> Backend:
        default = backend(QUALITY_BACKEND)
        if default is None:  # the reviewed list always has it
            raise HandlerFailed("no_backend")
        if preference != "speed":
            return default
        available = frozenset(
            b.application for b in BACKENDS
            if b.id in TEXT_BACKENDS and self._lifecycle.has(b.application)
        )  # fmt: skip
        chosen = select_text_backend(
            "speed", self._lifecycle.outlook, available, self._measured,
            prompt_chars=prompt_chars, max_tokens=max_tokens,
        )  # fmt: skip
        return chosen or default

    @contextmanager
    def _live(self, job_id: str) -> Iterator[None]:
        """Keep the text as it is written, for its owner to watch (ADR-0063), if that is on."""
        if self._texts is None:
            yield
            return
        with self._texts.writing(job_id) as add, live.listening(add):
            yield

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        if should_cancel():
            raise Canceled
        prompt = str(job.request["prompt"])
        max_tokens = int(job.request["max_tokens"])
        preference = str(job.request.get("preference", "quality"))
        chosen = self._choose(preference, len(prompt), max_tokens)
        app = self._app if chosen.id == QUALITY_BACKEND else chosen.application
        try:
            lease = self._lifecycle.ensure_ready(app, holder=job.id)
        except NotReady as not_ready:
            if not_ready.reason in RETRY_LATER:
                raise Deferred(f"app_{not_ready.reason}") from None
            raise HandlerFailed(f"app_{not_ready.reason}") from None
        try:
            with self._live(job.id):
                result = self._lifecycle.adapter(app).execute(
                    chosen.text_operation,
                    text_parameters(chosen, prompt, max_tokens),
                    grant,
                    should_cancel=should_cancel,
                )
        except AdapterCanceled:
            raise Canceled from None
        except AdapterRefused as refused:
            raise HandlerFailed(f"adapter_{refused}") from None
        finally:
            self._lifecycle.release(lease)
        text = str(result.output.get("text", ""))
        if len(text) > MAX_TEXT_CHARS:
            raise HandlerFailed("output_too_large")
        return {
            "text": text,
            "model": LABELS[chosen.id],
            "completion_tokens": int(result.output.get("completion_tokens") or 0),
            "backend": chosen.id,
        }
