"""The agent's time budget holds within a turn (stabilization R18).

Before the fix the budget was checked only at the start of a turn: a slow model call could run
past ``max_seconds`` and its action was still carried out, and a compute step always got the
profile's full compute timeout however little time was left.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from tests.unit.test_agent_runner import Sandbox, act, agent_job, build
from tests.unit.test_workflow_engine import GRANT


class TimedSandbox(Sandbox):
    def __init__(self) -> None:
        super().__init__()
        self.timeouts: list[int] = []

    def run(self, code: str, inputs: Any, *, timeout_seconds: int, **kwargs: Any) -> Any:
        self.timeouts.append(timeout_seconds)
        return super().run(code, inputs, timeout_seconds=timeout_seconds, **kwargs)


def test_an_action_returned_after_the_budget_is_not_carried_out() -> None:
    now = {"t": 0.0}

    def script() -> Iterator[Any]:
        now["t"] = 400.0  # the model call took longer than the 300 s budget
        yield act("compute_privately", {"department": "engineering"})

    runner, service, _, _ = build(script(), clock=lambda: now["t"])  # type: ignore[arg-type]
    result = runner(agent_job(), lambda: False, GRANT)
    assert result["stopped"] == "time_limit"
    assert service.calls == []  # before the fix: the late action still ran


def test_compute_gets_no_more_than_the_time_left() -> None:
    now = {"t": 0.0}
    sandbox = TimedSandbox()

    def script() -> Iterator[Any]:
        yield act("compute_privately", {"department": "engineering"})
        now["t"] = 295.0  # five seconds of the 300 s budget left
        yield act(
            "compute", {"code": "result = inputs['v'] / 2", "inputs": {"v": "c1.result.value"}}
        )
        yield act(answer="done")

    runner, _, _, _ = build(script(), sandbox=sandbox, clock=lambda: now["t"])  # type: ignore[arg-type]
    runner(agent_job(), lambda: False, GRANT)
    assert sandbox.timeouts == [5]  # the profile allows 20; only 5 were left


def test_a_planner_gone_after_tools_ran_ends_the_job_instead_of_replaying() -> None:
    """R49 (second audit): a Deferred from the planner after tools had run requeued the job,
    and the whole loop ran its tools (and releases) again."""
    import pytest

    from pel_core.jobs.worker import Deferred, HandlerFailed

    def script() -> Iterator[Any]:
        yield act("compute_privately", {"department": "engineering"})
        raise Deferred("app_backing_off")

    runner, service, _, _ = build(script())  # type: ignore[arg-type]
    with pytest.raises(HandlerFailed, match="model_unavailable"):
        runner(agent_job(), lambda: False, GRANT)
    assert service.calls == ["compute_privately"]  # ran once, never replayed

    def early() -> Iterator[Any]:
        raise Deferred("app_backing_off")

    runner, service, _, _ = build(iter(early, None))  # type: ignore[arg-type]
    with pytest.raises(Deferred):  # nothing ran yet: waiting and retrying is safe
        runner(agent_job(), lambda: False, GRANT)


def test_an_agents_search_arguments_are_parsed_like_a_direct_call() -> None:
    """R50 (second audit): the model's arguments went to the search handler as they came: a
    missing or wrong-typed field crashed the whole job, and top_k had no bound."""
    seen: list[dict[str, Any]] = []

    def search(job: Any, cancel: Any, grant: Any) -> Any:
        seen.append(dict(job.request))
        return {"results": []}

    bad: tuple[dict[str, Any], ...] = (
        {"query": "travel policy", "top_k": 500},  # out of bounds
        {"query": 7},  # wrong type
        {"query": "travel policy", "extra": "x"},  # unknown field
        {},  # missing
    )
    for arguments in bad:
        runner, _, _, _ = build([act("search_documents", arguments)], search=search)
        result = runner(agent_job(), lambda: False, GRANT)
        assert result["steps"][0]["outcome"] == "INVALID_ACTION", arguments
    assert seen == []  # none of them reached the handler
    runner, _, _, _ = build([act("search_documents", {"query": "travel policy"})], search=search)
    runner(agent_job(), lambda: False, GRANT)
    assert seen == [  # bounded defaults applied
        {"query": "travel policy", "top_k": 5, "strategy": "auto", "collection_id": None}
    ]
