"""``generate_structured_output`` (ADR-0047): the local model answers in the caller's shape.

The schema was read into the supported subset when the job was made and is read again here. Qwen4
on MCP-PEL's Ollama is guided by it; the answer is then parsed and validated by code. An answer
that does not follow it is asked for once more, with the places that were wrong, and if that fails
too the result says so and carries no output: a wrong shape is never passed off as a right one.
A valid shape says nothing about whether the content is true.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.lifecycle import LifecycleManager, NotReady
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.inference import RETRY_LATER, TEXT_APP, TEXT_MODEL, TEXT_MODEL_LABEL
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed
from pel_core.structured import SchemaRefused, check_output, guided, read_schema

GENERATE_STRUCTURED = "generate_structured_output"
ATTEMPTS = 2
SYSTEM = (
    "Answer with one JSON object that follows the given schema exactly: every required property, "
    "no others. Use only what the request says; where it does not say, use null if the schema "
    "allows it."
)


class GenerateStructured:
    def __init__(self, lifecycle: LifecycleManager, app_id: str = TEXT_APP) -> None:
        self._lifecycle = lifecycle
        self._app = app_id

    def __call__(
        self, job: Job, should_cancel: Callable[[], bool], grant: SignedGrant
    ) -> Mapping[str, Any]:
        if should_cancel():
            raise Canceled
        try:
            schema = read_schema(str(job.request["json_schema"]))
        except SchemaRefused:
            raise HandlerFailed("schema_not_supported") from None
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": str(job.request["prompt"])}]  # fmt: skip
        try:
            lease = self._lifecycle.ensure_ready(self._app, holder=job.id)
        except NotReady as not_ready:
            if not_ready.reason in RETRY_LATER:
                raise Deferred(f"app_{not_ready.reason}") from None
            raise HandlerFailed(f"app_{not_ready.reason}") from None
        problems: list[str] = []
        attempts = 0
        try:
            while attempts < ATTEMPTS:
                if should_cancel():
                    raise Canceled
                attempts += 1
                asked = messages
                if problems:
                    note = "Your last answer did not follow the schema at: " + "; ".join(problems)
                    asked = [*messages, {"role": "user", "content": f"{note}. Answer again."}]
                result = self._lifecycle.adapter(self._app).execute("ollama.chat", {
                    "model": TEXT_MODEL, "messages": asked,
                    "max_tokens": int(job.request["max_tokens"]), "temperature": 0.0,
                    "think": False, "format": guided(schema),
                }, grant, should_cancel=should_cancel)  # fmt: skip
                output, problems = check_output(str(result.output.get("text", "")), schema)
                if output is not None:
                    break
        except AdapterCanceled:
            raise Canceled from None
        except AdapterRefused as refused:
            raise HandlerFailed(f"adapter_{refused}") from None
        finally:
            self._lifecycle.release(lease)
        return {"valid": output is not None, "output_json": output, "problems": problems,
                "attempts": attempts, "model": TEXT_MODEL_LABEL}  # fmt: skip
