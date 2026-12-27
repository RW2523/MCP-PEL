"""The immutable result of a policy check.

One decision answers one question. The five questions are kept separate so
that being allowed to run something never implies being allowed to release
its result.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import model_validator

from pel_core.schemas._base import Contract, Identifier, UtcDatetime
from pel_core.schemas.release import OutputContract


class PolicyCheck(StrEnum):
    EXECUTION = "allow_execution"
    READ = "authorize_read"
    EFFECT = "authorize_effect"
    RELEASE = "allow_release"
    ARTIFACT_ACCESS = "allow_artifact_access"


class DecisionEffect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    APPROVAL_REQUIRED = "approval_required"


class ReasonCode(StrEnum):
    """Internal reason for audit. Not shown to untrusted callers."""

    PERMITTED_BY_POLICY = "permitted_by_policy"
    NO_MATCHING_POLICY = "no_matching_policy"
    EXPLICIT_DENY = "explicit_deny"
    CONTEXT_INACTIVE = "context_inactive"
    DEVICE_NOT_ENROLLED = "device_not_enrolled"
    APPROVAL_NEEDED = "approval_needed"
    GUARD_UNAVAILABLE = "guard_unavailable"
    IDENTITY_UNRESOLVED = "identity_unresolved"
    UNREGISTERED_CAPABILITY = "unregistered_capability"
    INVALID_INPUT = "invalid_input"
    RELEASE_NOT_AUTHORIZED = "release_not_authorized"
    OUTPUT_NOT_IN_CONTRACT = "output_not_in_contract"
    GROUP_TOO_SMALL = "group_too_small"
    INTERNAL_FAILURE = "internal_failure"
    BUDGET_EXHAUSTED = "budget_exhausted"
    DIFFERENCING_RISK = "differencing_risk"
    GRANT_NO_LONGER_VALID = "grant_no_longer_valid"
    QUOTA_EXCEEDED = "quota_exceeded"
    APPROVAL_PENDING = "approval_pending"
    APPROVAL_DENIED = "approval_denied"
    STEP_FAILED = "step_failed"
    """A workflow or agent step's application failed or was unavailable (not a denial)."""
    RESULT_UNAVAILABLE = "result_unavailable"
    EMERGENCY_STOP = "emergency_stop"
    OUTSIDE_CLIENT_SCOPE = "outside_client_scope"
    """The application the person uses is not allowed this tool's group (ADR-0045)."""
    """The owner's emergency stop is in force (F1, ADR-0033): only a few read-only tools answer."""
    """A job result asked for before it exists or after it was erased (not a denial)."""


class Obligation(StrEnum):
    """Things the caller of the policy engine must do if it proceeds."""

    AUDIT_REQUIRED = "audit_required"
    CUMULATIVE_DISCLOSURE_CHECK = "cumulative_disclosure_check"
    RECEIPT_REQUIRED = "receipt_required"


class PolicyDecision(Contract):
    decision_id: Identifier
    check: PolicyCheck
    effect: DecisionEffect
    reason: ReasonCode
    policy_version: Identifier
    decided_at: UtcDatetime
    policy_id: Identifier | None = None
    expires_at: UtcDatetime | None = None
    permitted_resources: frozenset[Identifier] = frozenset()
    permitted_backends: frozenset[Identifier] = frozenset()
    output_contract: OutputContract | None = None
    obligations: frozenset[Obligation] = frozenset()
    review_id: Identifier | None = None

    @model_validator(mode="after")
    def _only_allow_grants_anything(self) -> Self:
        if self.effect is DecisionEffect.ALLOW:
            if self.policy_id is None:
                raise ValueError("an allow decision must name the policy that permits it")
            if self.expires_at is None or self.expires_at <= self.decided_at:
                raise ValueError("an allow decision must expire after it was decided")
            if self.check is PolicyCheck.RELEASE and self.output_contract is None:
                raise ValueError("a release allow must carry an output contract")
        else:
            granted = (
                self.permitted_resources
                or self.permitted_backends
                or self.output_contract is not None
            )
            if granted:
                raise ValueError("a non-allow decision cannot grant resources, backends or output")
        if (self.effect is DecisionEffect.APPROVAL_REQUIRED) != (self.review_id is not None):
            raise ValueError("review_id is set exactly when approval is required")
        return self

    @property
    def allowed(self) -> bool:
        return self.effect is DecisionEffect.ALLOW

    @classmethod
    def deny(
        cls,
        *,
        decision_id: str,
        check: PolicyCheck,
        policy_version: str,
        decided_at: UtcDatetime,
        reason: ReasonCode = ReasonCode.NO_MATCHING_POLICY,
    ) -> Self:
        """The default outcome. Anything not explicitly permitted ends here."""
        return cls(
            decision_id=decision_id,
            check=check,
            effect=DecisionEffect.DENY,
            reason=reason,
            policy_version=policy_version,
            decided_at=decided_at,
        )
