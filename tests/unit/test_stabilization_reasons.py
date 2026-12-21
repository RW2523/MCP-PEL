"""Audit reasons say what happened (stabilization R26).

A failed workflow step and a request for an expired or unfinished job result were both audited
as ``no_matching_policy``, as though policy had refused them. Reasons are internal (audit only,
never shown to callers), but an operator reading the audit log must not mistake an outage or a
not-yet-finished job for a policy decision.
"""

from __future__ import annotations

from typing import Any

from pel_core.gateway.app import DevGateway
from pel_core.schemas import ErrorCode, ReasonCode


def test_a_failed_step_is_not_recorded_as_a_policy_answer(
    gateway: DevGateway, context_for: Any
) -> None:
    ctx = context_for("analyst")

    def reason_after(outcome: str, code: ErrorCode | None = None) -> ReasonCode | None:
        gateway.service.record_step(ctx, "generate_text", outcome, code)
        return gateway.audit.events[-1].reason

    assert reason_after("error", ErrorCode.BACKEND_UNHEALTHY) is ReasonCode.STEP_FAILED
    assert reason_after("denied", ErrorCode.POLICY_DENIED) is ReasonCode.NO_MATCHING_POLICY
    assert reason_after("allowed") is None
