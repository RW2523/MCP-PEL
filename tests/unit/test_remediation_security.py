"""Remediation S1 and S2, offline: stored results and notifications are authorized again at the
moment they leave. The services tests (``test_remediation_results.py``,
``test_remediation_notify.py``) run the same paths over HTTP with real Keycloak and PostgreSQL."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from tests.unit.test_final_security import ctx
from tests.unit.test_stabilization_outputs import _job

from pel_core.errors import PelError
from pel_core.gateway.job_tools import JobTools, _carried
from pel_core.jobs.worker import HandlerFailed
from pel_core.notifications import SendNotification
from pel_core.schemas import ErrorCode, ReasonCode, TrustedContext

ASK_RESULT = {
    "intent": "private_aggregate", "answer": "x", "grounded": True,
    "steps": [{"capability": "compute_privately", "outcome": "succeeded"},
              {"capability": "search_documents", "outcome": "POLICY_DENIED"}],
    "releases": [], "capabilities": [], "pcad": {}, "results": [],
}  # fmt: skip


class Store:
    def __init__(self, job: Any) -> None:
        self.job = job

    def get_for_owner(self, ctx: TrustedContext, job_id: str) -> Any:
        return self.job


def tools(job: Any, permits: Any = None) -> JobTools:
    jobs = JobTools(Store(job))  # type: ignore[arg-type]
    if permits is not None:
        jobs.bind_permits(permits)
    return jobs


def refusal(jobs: JobTools, who: TrustedContext) -> PelError:
    with pytest.raises(PelError) as raised:
        jobs.get_job_result(who, {"job_id": "job-" + "0" * 32})
    return raised.value


def test_only_the_steps_that_ran_count_as_carried() -> None:
    lineage = {"lineage": [
        {"node": "a", "capability": "format_text", "outcome": "succeeded"}]}  # fmt: skip
    ran = "succeeded"
    agent = {"steps": [{"id": "1", "tool": "compute", "outcome": ran},
                       {"id": "2", "tool": "compare_privately", "outcome": ran}]}  # fmt: skip
    assert _carried(_job("ask", ASK_RESULT)) == {"compute_privately"}
    assert _carried(_job("run_workflow", lineage)) == {"format_text"}
    assert _carried(_job("run_agent", agent)) == {"compute", "compare_privately"}


def test_without_a_policy_no_stored_result_is_released() -> None:
    error = refusal(tools(_job("ask", ASK_RESULT)), ctx())
    assert (error.code, error.reason) == (ErrorCode.POLICY_DENIED, ReasonCode.GRANT_NO_LONGER_VALID)


def test_a_result_needs_every_carried_tool_to_be_permitted_now() -> None:
    def permits(who: TrustedContext, name: str) -> bool | None:
        return {"ask": True, "compute_privately": False}.get(name)

    error = refusal(tools(_job("ask", ASK_RESULT), permits), ctx())
    assert error.code is ErrorCode.POLICY_DENIED
    allowed = tools(_job("ask", ASK_RESULT), lambda who, name: True)
    assert allowed.get_job_result(ctx(), {"job_id": "job-" + "0" * 32})["state"] == "succeeded"


def test_names_that_are_not_tools_do_not_block_a_result() -> None:
    lineage = {"workflow": "w", "lineage": [
        {"node": "a", "capability": "format_text", "outcome": "succeeded"}]}  # fmt: skip

    def permits(who: TrustedContext, name: str) -> bool | None:
        return True if name == "run_workflow" else None  # format_text is a transform

    jobs = tools(_job("run_workflow", lineage), permits)
    assert jobs._still_permitted(ctx(), _job("run_workflow", lineage))


def test_a_result_made_under_a_grant_needs_that_grant_to_be_live() -> None:
    job = dataclasses.replace(_job("ask", ASK_RESULT), grant_id="grant-old")
    jobs = tools(job, lambda who, name: True)
    assert refusal(jobs, ctx()).code is ErrorCode.POLICY_DENIED  # no live grant
    other = ctx().model_copy(update={"grant_id": "grant-new", "purpose": "financial_reporting"})
    assert refusal(jobs, other).code is ErrorCode.POLICY_DENIED  # a different grant
    same = ctx().model_copy(update={"grant_id": "grant-old", "purpose": "financial_reporting"})
    assert jobs.get_job_result(same, {"job_id": "job-" + "0" * 32})["state"] == "succeeded"


class _Owner:
    def resolve_job_owner(self, **_: object) -> TrustedContext:
        return ctx()


def test_a_notification_job_asks_the_policy_when_it_sends() -> None:
    sent: list[str] = []
    recorded: list[str] = []

    class Notifier:
        def send(self, text: str) -> int:
            sent.append(text)
            return 1

    handler = SendNotification(
        _Owner(), None, Notifier(),  # type: ignore[arg-type]
        lambda who, capability, outcome: recorded.append(outcome),
        "user-analyst-a", lambda who, name: False,
    )  # fmt: skip
    job = dataclasses.replace(
        _job("send_agent_notification", {}),
        user_id="user-analyst-a",
        request={"text": "hi", "approval_id": "appr-1"},
    )
    with pytest.raises(HandlerFailed, match="not_authorized"):
        handler(job, lambda: False, None)  # type: ignore[arg-type]
    assert sent == []
    assert recorded == ["denied"]
