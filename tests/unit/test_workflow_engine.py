"""P6.1 workflow engine with fakes: parallelism within reservations, final denials, fallbacks."""

from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.jobs.worker import HandlerFailed
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.registry.jobs import INFERENCE_CAPABILITIES
from pel_core.resources import Reservation
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.workflows import WorkflowTemplate, validate_template
from pel_core.workflows.engine import WorkflowEngine

CAPS = {c.name: c for c in (*BUILTIN_CAPABILITIES, *INFERENCE_CAPABILITIES)}
GRANT = SignedGrant(grant_id="xg", key_id="k", body_canonical="{}", signature="s")
PAIR = {
    "id": "pair", "version": 1, "description": "two texts, joined", "max_parallel": 2,
    "inputs": {"topic": {"type": "string", "max_length": 50}},
    "nodes": [
        {"id": "a", "capability": "generate_text", "fallback": "a_fixed",
         "arguments": {"prompt": "$input.topic", "max_tokens": 10}},
        {"id": "a_fixed", "capability": "format_text",
         "arguments": {"text": "fixed {{input.topic}}"}},
        {"id": "b", "capability": "generate_text",
         "arguments": {"prompt": "$input.topic", "max_tokens": 11}},
        {"id": "join", "capability": "format_text", "depends_on": ["a", "b"],
         "arguments": {"text": "{{node.a.result.text}} | {{node.b.result.text}}"}},
    ],
    "outputs": {"text": "$node.join.result.text"},
}  # fmt: skip


def ctx() -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id="u", tenant_id="t", roles=frozenset({"financial_analyst"}), client_id="c",
        device_id="d", device_enrolled=True, session_id="s",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE, issued_at=now - timedelta(minutes=1),
        expires_at=now + timedelta(hours=1), policy_version="pv",
    )  # fmt: skip


class Owners:
    def __init__(self, fail_after: int | None = None) -> None:
        self.calls = 0
        self.fail_after = fail_after

    def resolve_job_owner(self, **_: Any) -> TrustedContext | None:
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            return None  # the grant was revoked meanwhile
        return ctx()


class Issuer:
    key_id, public_key = "k", None

    def __init__(self, refuse: bool = False) -> None:
        self.refuse = refuse

    def issue(self, job: Job, lease: timedelta) -> SignedGrant | None:
        return None if self.refuse else GRANT


class Verifier:
    def verify(self, grant: SignedGrant | None, job: Job) -> bool:
        return grant is not None


class Service:
    def __init__(self) -> None:
        self.steps: list[tuple[str, str]] = []

    def call(self, *_: Any) -> dict[str, Any]:
        raise AssertionError("no gateway capability in this template")

    def record_step(self, ctx: Any, capability: str, outcome: str, error_code: Any = None) -> None:
        self.steps.append((capability, outcome))


class Ledger:
    """Room for ``capacity`` reservations at once; records the peak."""

    def __init__(self, capacity: int) -> None:
        self.capacity, self.held, self.peak = capacity, 0, 0
        self.lock = threading.Lock()

    def reserve(self, kind: str, holder: str, mib: int, ttl: Any) -> Reservation | None:
        with self.lock:
            if self.held >= self.capacity:
                return None
            self.held += 1
            self.peak = max(self.peak, self.held)
            return Reservation(f"rsv-{holder[-32:]}", kind, holder, mib, datetime.now(UTC))

    def release(self, reservation: Reservation, reason: str = "released") -> None:
        with self.lock:
            self.held -= 1


class Texts:
    """A generate_text handler that takes a moment and records how many run at once."""

    def __init__(
        self, reply: str = "ok", fail: str | None = None, only_node_a: bool = False
    ) -> None:
        self.reply, self.fail, self.only_node_a = reply, fail, only_node_a
        self.running = self.peak = 0
        self.lock = threading.Lock()

    def __call__(self, job: Job, should_cancel: Any, grant: SignedGrant) -> dict[str, Any]:
        is_a = job.request.get("max_tokens") == 10
        if self.fail and (is_a or not self.only_node_a):
            raise HandlerFailed(self.fail)
        if self.only_node_a and not is_a:
            return {"text": "ok", "model": "m", "completion_tokens": 1}
        with self.lock:
            self.running += 1
            self.peak = max(self.peak, self.running)
        time.sleep(0.2)
        with self.lock:
            self.running -= 1
        return {"text": self.reply, "model": "m", "completion_tokens": 1}


def job() -> Job:
    now = datetime.now(UTC)
    return Job(
        id="job-" + "1" * 32, tenant_id="t", user_id="u", agent_id=None, client_id="c",
        grant_id="g", request_digest="d", capability="run_workflow", side_effect="none",
        state=JobState.RUNNING, attempts=1, max_attempts=2, lease_owner="w",
        lease_expires_at=now + timedelta(minutes=1), not_before=now,
        deadline=now + timedelta(minutes=10),
        request={"workflow": "pair_v1", "inputs": {"topic": "lighthouses"}}, result=None,
        error_code=None,
    )  # fmt: skip


def engine(
    texts: Texts, ledger: Ledger | None = None, **kwargs: Any
) -> tuple[WorkflowEngine, Service]:
    template = validate_template(WorkflowTemplate.model_validate(PAIR, strict=False), CAPS)
    service = Service()
    fakes: dict[str, Any] = {
        "owners": kwargs.get("owners", Owners()),
        "issuer": kwargs.get("issuer", Issuer()),
        "verifier": Verifier(),
        "resources": ledger,
    }
    built = WorkflowEngine(
        templates={"pair_v1": template},
        service=service,
        handlers={"generate_text": texts},
        **fakes,
    )
    return built, service


@pytest.mark.parametrize("capacity", [1, 2])
def test_parallel_branches_stay_within_reservations(capacity: int) -> None:
    texts, ledger = Texts(), Ledger(capacity)
    built, service = engine(texts, ledger)
    result = built(job(), lambda: False, GRANT)
    assert result["outputs"] == {"text": "ok | ok"}
    assert ledger.peak <= capacity
    assert texts.peak == capacity  # ran in parallel exactly as far as memory allowed
    assert ledger.held == 0
    assert service.steps == [("generate_text", "allowed")] * 2


def test_an_unavailable_node_uses_its_fallback_and_nothing_more() -> None:
    built, service = engine(Texts(fail="app_failed", only_node_a=True), Ledger(2))
    result = built(job(), lambda: False, GRANT)
    assert result["fallbacks_used"] == ["a"]
    assert result["outputs"] == {"text": "fixed lighthouses | ok"}
    assert {e["capability"] for e in result["lineage"]} <= {"generate_text", "format_text"}
    assert ("generate_text", "error") in service.steps


def test_a_node_without_a_fallback_fails_the_run_safely() -> None:
    built, _ = engine(Texts(fail="app_failed"), Ledger(2))
    with pytest.raises(HandlerFailed, match="workflow_step_failed"):
        built(job(), lambda: False, GRANT)


def test_an_ungrounded_text_falls_back_to_the_fixed_wording() -> None:
    built, _ = engine(Texts(reply="the answer is 42", only_node_a=True), Ledger(2))
    result = built(job(), lambda: False, GRANT)  # 42 is not in node a's prompt
    assert result["fallbacks_used"] == ["a"]
    assert result["outputs"] == {"text": "fixed lighthouses | ok"}


@pytest.mark.parametrize(
    "kwargs",
    [{"issuer": Issuer(refuse=True)}, {"owners": Owners(fail_after=1)}],
)
def test_authorization_lost_mid_run_stops_without_fallback(kwargs: dict[str, Any]) -> None:
    built, _ = engine(Texts(), Ledger(2), **kwargs)
    with pytest.raises(HandlerFailed, match="not_authorized"):
        built(job(), lambda: False, GRANT)


def test_a_denied_node_never_uses_its_fallback() -> None:
    built, _ = engine(Texts(fail="not_authorized"), Ledger(2))
    with pytest.raises(HandlerFailed, match="not_authorized"):
        built(job(), lambda: False, GRANT)


def test_inputs_must_match_the_template_exactly() -> None:
    built, _ = engine(Texts(), Ledger(2))
    bad = job()
    for inputs in (
        {},
        {"topic": "x", "extra": "y"},
        {"topic": ""},
        {"topic": "x" * 51},
        {"topic": 3},
    ):
        bad.request["inputs"] = inputs
        with pytest.raises(HandlerFailed, match="bad_inputs"):
            built(bad, lambda: False, GRANT)
