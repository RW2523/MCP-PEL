"""The job state machine: every pair of states is either allowed by the table or refused."""

from __future__ import annotations

import itertools

import pytest

from pel_core.jobs import TERMINAL, IllegalTransition, JobState, check_transition
from pel_core.jobs.states import allowed_from
from pel_core.jobs.store import backoff, request_digest

ALLOWED = {
    (JobState.QUEUED, JobState.RUNNING), (JobState.QUEUED, JobState.CANCELED),
    (JobState.QUEUED, JobState.TIMED_OUT),
    (JobState.RUNNING, JobState.SUCCEEDED), (JobState.RUNNING, JobState.FAILED),
    (JobState.RUNNING, JobState.CANCEL_REQUESTED), (JobState.RUNNING, JobState.RETRY_WAIT),
    (JobState.RUNNING, JobState.TIMED_OUT),
    (JobState.RETRY_WAIT, JobState.RUNNING), (JobState.RETRY_WAIT, JobState.CANCELED),
    (JobState.RETRY_WAIT, JobState.FAILED), (JobState.RETRY_WAIT, JobState.TIMED_OUT),
    (JobState.CANCEL_REQUESTED, JobState.CANCELED), (JobState.CANCEL_REQUESTED, JobState.SUCCEEDED),
    (JobState.CANCEL_REQUESTED, JobState.FAILED), (JobState.CANCEL_REQUESTED, JobState.TIMED_OUT),
}  # fmt: skip


@pytest.mark.parametrize(("current", "target"), list(itertools.product(JobState, JobState)))
def test_every_transition_is_exactly_as_specified(current: JobState, target: JobState) -> None:
    if (current, target) in ALLOWED:
        check_transition(current, target)
    else:
        with pytest.raises(IllegalTransition):
            check_transition(current, target)


def test_terminal_states_have_no_way_out() -> None:
    assert {JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELED, JobState.TIMED_OUT} == TERMINAL
    for state in TERMINAL:
        assert allowed_from(state) == frozenset()


def test_backoff_grows_and_is_capped() -> None:
    assert [backoff(n).total_seconds() for n in (1, 2, 3, 4)] == [1, 2, 4, 8]
    assert backoff(50).total_seconds() == 300


def test_request_digest_is_canonical() -> None:
    a = request_digest("mock_long_task", {"value": 1, "duration_ms": 5})
    b = request_digest("mock_long_task", {"duration_ms": 5, "value": 1})
    assert a == b
    assert a != request_digest("mock_long_task", {"value": 2, "duration_ms": 5})
    assert a != request_digest("other_task", {"value": 1, "duration_ms": 5})
