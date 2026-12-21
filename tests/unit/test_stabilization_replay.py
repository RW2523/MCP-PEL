"""A planner that goes away mid-job never makes the job run its releases again (R49).

When the planner app became not-ready after steps had run, ``ask`` (replanning, interpretation)
and the agent loop let ``Deferred`` escape: the job was requeued and restarted from the start, so
steps already released ran again and spent the release budget and the yes/no cap a second time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from pel_core.adapters.lifecycle import Lease, NotReady
from pel_core.jobs.ask import Ask
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.states import JobState
from pel_core.jobs.store import Job
from pel_core.registry.builtin import BUILTIN_CAPABILITIES
from pel_core.schemas import RecipientProfile, TrustedContext

GRANT = SignedGrant(grant_id="xg", key_id="k", body_canonical="{}", signature="s")
COUNT = {"operation": "count", "resource": "finance_db",
         "parameters": {"field": "salary_usd", "department": "engineering"}}  # fmt: skip
RELEASE = {"status": "succeeded",
           "result": {"department": "engineering", "field": "salary_usd", "operation": "count",
                      "value": 14},
           "release": {"format": "aggregate", "policy_id": "financial_reporting_v1",
                       "receipt_id": "rcpt-" + "1" * 32}}  # fmt: skip


def _ctx() -> TrustedContext:
    now = datetime.now(UTC)
    return TrustedContext(
        user_id="u", tenant_id="t", roles=frozenset({"financial_analyst"}), client_id="c",
        device_id="d", device_enrolled=True, session_id="s",
        recipient_profile=RecipientProfile.EXTERNAL_SAFE, issued_at=now,
        expires_at=now + timedelta(hours=1), policy_version="pv",
    )  # fmt: skip


class Service:
    def __init__(self) -> None:
        self.calls = 0

    def visible_capabilities(self, ctx: Any) -> Any:
        return BUILTIN_CAPABILITIES

    def would_allow(self, *_: Any) -> bool:
        return True

    def call(self, ctx: Any, name: Any, arguments: Any) -> dict[str, Any]:
        self.calls += 1
        return RELEASE


class Lifecycle:
    """Ready for the plan, then gone (backing off) when the answer is to be worded."""

    def __init__(self) -> None:
        self.asked = 0

    def ensure_ready(self, app_id: str, holder: str) -> Lease:
        self.asked += 1
        if self.asked > 1:
            raise NotReady("backing_off")
        return Lease(app_id, "lease-1", holder)

    def release(self, lease: Lease) -> None:
        return None

    def adapter(self, app_id: str) -> Any:
        plan = {"intent": "private_aggregate",
                "steps": [{"capability": "compute_privately", "arguments": COUNT}]}  # fmt: skip
        output = {"content": plan, "model_id": "m", "latency_seconds": 0.1}
        return SimpleNamespace(execute=lambda *a, **k: SimpleNamespace(output=output))


def test_ask_keeps_its_releases_when_the_planner_goes_away() -> None:
    service, lifecycle = Service(), Lifecycle()
    owners = SimpleNamespace(resolve_job_owner=lambda **_: _ctx())
    now = datetime.now(UTC)
    job = Job(
        id="job-" + "2" * 32, tenant_id="t", user_id="u", agent_id=None, client_id="c",
        grant_id=None, request_digest="d", capability="ask", side_effect="private_write",
        state=JobState.RUNNING, attempts=1, max_attempts=1, lease_owner="w",
        lease_expires_at=now + timedelta(minutes=1), not_before=now,
        deadline=now + timedelta(minutes=10), request={"request": "How many in engineering?"},
        result=None, error_code=None,
    )  # fmt: skip
    ask = Ask(service, owners, lifecycle)  # type: ignore[arg-type]
    result = ask(job, lambda: False, GRANT)  # before the fix: Deferred escaped (job requeued)
    assert service.calls == 1  # the release ran once and is kept
    assert result["releases"] == [RELEASE]
    assert result["answer"] is None  # no model to word it; the released value is returned
