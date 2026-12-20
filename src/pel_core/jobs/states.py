"""Job states and the only transitions allowed between them (blueprint 13.1).

Execution success is not disclosure: a ``succeeded`` job holds a private result; releasing it is
a separate, separately authorized step (P3.2).
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    CANCEL_REQUESTED = "cancel_requested"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELED = "canceled"
    TIMED_OUT = "timed_out"


TERMINAL = frozenset({JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELED, JobState.TIMED_OUT})

_ALLOWED = MappingProxyType(
    {
        JobState.QUEUED: frozenset({JobState.RUNNING, JobState.CANCELED, JobState.TIMED_OUT}),
        JobState.RUNNING: frozenset(
            {
                JobState.SUCCEEDED,
                JobState.FAILED,
                JobState.CANCEL_REQUESTED,
                JobState.RETRY_WAIT,
                JobState.TIMED_OUT,
            }
        ),
        JobState.RETRY_WAIT: frozenset(
            {JobState.RUNNING, JobState.CANCELED, JobState.FAILED, JobState.TIMED_OUT}
        ),
        # A job asked to stop may still finish first; the worker reports what really happened.
        JobState.CANCEL_REQUESTED: frozenset(
            {JobState.CANCELED, JobState.SUCCEEDED, JobState.FAILED, JobState.TIMED_OUT}
        ),
    }
)


class IllegalTransition(ValueError):
    pass


def check_transition(current: JobState, target: JobState) -> None:
    if target not in _ALLOWED.get(current, frozenset()):
        raise IllegalTransition(f"{current.value} -> {target.value}")


def allowed_from(current: JobState) -> frozenset[JobState]:
    return _ALLOWED.get(current, frozenset())
