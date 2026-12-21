"""The egress reference monitor. Nothing leaves without passing through here.

The guard is deterministic and independent of whatever produced the value. It
trusts only the policy decision it is handed, and it re-checks that decision
against the clock at the moment of release. Any doubt is a denial.
"""

from __future__ import annotations

from pel_core.clock import Clock
from pel_core.errors import PelError
from pel_core.runtime.aggregate import AggregateRequest, CompareRequest, PrivateAggregate
from pel_core.schemas import (
    ErrorCode,
    OutputContract,
    PolicyCheck,
    PolicyDecision,
    ReasonCode,
    ReleaseEnvelope,
    ReleaseFormat,
    ReleaseInfo,
)
from pel_core.schemas.release import ReleaseScalar


def _deny(reason: ReasonCode) -> PelError:
    return PelError(ErrorCode.RELEASE_DENIED, reason)


class ReleaseGuard:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    def _contract(self, decision: PolicyDecision, release_format: ReleaseFormat) -> OutputContract:
        """Return the output contract if ``decision`` authorizes this release right now."""
        if decision.check is not PolicyCheck.RELEASE or not decision.allowed:
            raise _deny(ReasonCode.RELEASE_NOT_AUTHORIZED)
        if decision.expires_at is None or self._clock() >= decision.expires_at:
            raise _deny(ReasonCode.RELEASE_NOT_AUTHORIZED)
        contract = decision.output_contract
        if contract is None or release_format not in contract.formats:
            raise _deny(ReasonCode.OUTPUT_NOT_IN_CONTRACT)
        return contract

    def release_aggregate(
        self,
        *,
        request: AggregateRequest,
        computation: PrivateAggregate,
        decision: PolicyDecision,
    ) -> ReleaseEnvelope:
        """Release one aggregate value, or raise RELEASE_DENIED.

        The cohort-size check happens before the value is derived, so a result
        over a small or empty group is never even computed for output.
        """
        contract = self._contract(decision, ReleaseFormat.AGGREGATE)
        floor = contract.minimum_group_size
        if floor is None or computation.cohort_size < floor:
            raise _deny(ReasonCode.GROUP_TOO_SMALL)

        value: int
        if request.operation == "calculate_average":
            value = round(computation.total / computation.cohort_size)
        elif request.operation == "calculate_total":
            value = computation.total
        else:
            value = computation.cohort_size

        result: dict[str, ReleaseScalar] = {
            "department": request.parameters.department,
            "field": request.parameters.field,
            "operation": request.operation,
            "value": value,
        }
        if not set(result) <= contract.permitted_fields or set(result) & contract.deny_fields:
            raise _deny(ReasonCode.OUTPUT_NOT_IN_CONTRACT)
        if decision.policy_id is None:
            raise _deny(ReasonCode.RELEASE_NOT_AUTHORIZED)
        return ReleaseEnvelope(
            result=result,
            release=ReleaseInfo(format=ReleaseFormat.AGGREGATE, policy_id=decision.policy_id),
        )

    def release_predicate(
        self,
        *,
        request: CompareRequest,
        computation: PrivateAggregate,
        decision: PolicyDecision,
    ) -> ReleaseEnvelope:
        """Release one boolean about an aggregate (P6.3), or raise RELEASE_DENIED. Same cohort
        floor as an aggregate; the ledger caps how many thresholds one cohort may be asked."""
        contract = self._contract(decision, ReleaseFormat.BOOLEAN)
        floor = contract.minimum_group_size
        if floor is None or computation.cohort_size < floor:
            raise _deny(ReasonCode.GROUP_TOO_SMALL)
        if request.operation == "calculate_average":
            value = round(computation.total / computation.cohort_size)
        elif request.operation == "calculate_total":
            value = computation.total
        else:
            value = computation.cohort_size
        holds = (
            value > request.threshold
            if request.comparison == "above"
            else (value < request.threshold)
        )
        result: dict[str, ReleaseScalar] = {
            "department": request.parameters.department,
            "field": request.parameters.field,
            "operation": request.operation,
            "comparison": request.comparison,
            "threshold": request.threshold,
            "holds": holds,
        }
        if not set(result) <= contract.permitted_fields or set(result) & contract.deny_fields:
            raise _deny(ReasonCode.OUTPUT_NOT_IN_CONTRACT)
        if decision.policy_id is None:
            raise _deny(ReasonCode.RELEASE_NOT_AUTHORIZED)
        return ReleaseEnvelope(
            result=result,
            release=ReleaseInfo(format=ReleaseFormat.BOOLEAN, policy_id=decision.policy_id),
        )
