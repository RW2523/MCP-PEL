"""The generate_text handler: fixed model, lease always released, outcomes become safe codes."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from pel_core.adapters import AdapterCanceled, AdapterRefused, RunResult
from pel_core.adapters.lifecycle import Lease, NotReady
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.inference import GenerateText
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.jobs.worker import Canceled, Deferred, HandlerFailed

GRANT = SignedGrant(grant_id="xg-1", key_id="k", body_canonical="{}", signature="s")


class StubAdapter:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> RunResult:
        self.calls.append({"operation": operation, "grant": grant, **parameters})
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return RunResult(output=self.outcome)


class StubLifecycle:
    def __init__(self, adapter: StubAdapter, not_ready: str | None = None) -> None:
        self._adapter = adapter
        self.not_ready = not_ready
        self.released: list[str] = []

    def ensure_ready(self, app_id: str, holder: str) -> Lease:
        if self.not_ready:
            raise NotReady(self.not_ready)
        return Lease(app_id, "lease-1", holder)

    def adapter(self, app_id: str) -> StubAdapter:
        return self._adapter

    def release(self, lease: Lease) -> None:
        self.released.append(lease.lease_id)


def job() -> Job:
    now = datetime(2026, 12, 20, tzinfo=UTC)
    return Job(
        id="job-" + "0" * 32,
        tenant_id="t",
        user_id="u",
        agent_id=None,
        client_id="c",
        grant_id="g",
        request_digest="d",
        capability="generate_text",
        side_effect="none",
        state=JobState.RUNNING,
        attempts=1,
        max_attempts=2,
        lease_owner="w",
        lease_expires_at=now,
        not_before=now,
        deadline=now,
        # A stored "model" (from a forged or migrated row) must be ignored.
        request={"prompt": "hello", "max_tokens": 32, "model": "llama3.1:latest"},
        result=None,
        error_code=None,
    )


def run(lifecycle: StubLifecycle) -> Mapping[str, Any]:
    return GenerateText(lifecycle)(job(), lambda: False, GRANT)  # type: ignore[arg-type]


def test_fixed_model_grant_passed_and_lease_released() -> None:
    adapter = StubAdapter({"text": "hi", "completion_tokens": 2, "model": "ignored"})
    lifecycle = StubLifecycle(adapter)
    assert run(lifecycle) == {"text": "hi", "model": "qwen4-35b-a3b", "completion_tokens": 2,
                              "backend": "ollama-qwen4"}  # fmt: skip
    call = adapter.calls[0]
    assert (call["operation"], call["model"], call["think"], call["grant"]) == (
        "ollama.chat",
        "qwen4:35b-a3b",
        False,
        GRANT,
    )
    assert lifecycle.released == ["lease-1"]


@pytest.mark.parametrize(
    ("reason", "kind", "code"),
    [
        ("backing_off", Deferred, "app_backing_off"),
        ("insufficient_resources", Deferred, "app_insufficient_resources"),
        ("failed", HandlerFailed, "app_failed"),
        ("incompatible", HandlerFailed, "app_incompatible"),
    ],
)
def test_not_ready_defers_or_fails(reason: str, kind: type[Exception], code: str) -> None:
    with pytest.raises(kind) as raised:
        run(StubLifecycle(StubAdapter({}), not_ready=reason))
    assert getattr(raised.value, "reason", getattr(raised.value, "code", None)) == code


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (AdapterRefused("model_not_allowed"), HandlerFailed),
        (AdapterCanceled(), Canceled),
    ],
)
def test_adapter_outcomes_release_the_lease(error: Exception, kind: type[Exception]) -> None:
    lifecycle = StubLifecycle(StubAdapter(error))
    with pytest.raises(kind):
        run(lifecycle)
    assert lifecycle.released == ["lease-1"]


def test_oversized_output_fails() -> None:
    with pytest.raises(HandlerFailed, match="output_too_large"):
        run(StubLifecycle(StubAdapter({"text": "x" * 32_001, "completion_tokens": 1})))


def test_unsafe_codes_are_replaced() -> None:
    assert HandlerFailed("Traceback: secret").code == "handler_failed"
    assert Deferred("x y").reason == "deferred"
