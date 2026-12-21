"""Adapter-backed job handlers (P4.2): ``generate_text`` through MCP-PEL's own Ollama.

The model is chosen here, never by the caller. The handler holds a lifecycle lease for the whole
call (so the application is not stopped under it), passes the verified grant to the adapter, and
turns adapter outcomes into fixed codes. The prompt and the generated text stay in this process
and the job row; nothing is logged.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.lifecycle import LifecycleManager, NotReady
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


class GenerateText:
    def __init__(self, lifecycle: LifecycleManager, app_id: str = TEXT_APP) -> None:
        self._lifecycle = lifecycle
        self._app = app_id

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        if should_cancel():
            raise Canceled
        try:
            lease = self._lifecycle.ensure_ready(self._app, holder=job.id)
        except NotReady as not_ready:
            if not_ready.reason in RETRY_LATER:
                raise Deferred(f"app_{not_ready.reason}") from None
            raise HandlerFailed(f"app_{not_ready.reason}") from None
        try:
            result = self._lifecycle.adapter(self._app).execute(
                "ollama.chat",
                {
                    "model": TEXT_MODEL,
                    "messages": [{"role": "user", "content": str(job.request["prompt"])}],
                    "max_tokens": int(job.request["max_tokens"]),
                    "temperature": 0.0,
                    "think": False,
                },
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
            "model": TEXT_MODEL_LABEL,
            "completion_tokens": int(result.output.get("completion_tokens", 0)),
        }
