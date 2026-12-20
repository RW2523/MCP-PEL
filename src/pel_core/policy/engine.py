"""The policy reference monitor's interface, and the P1 allow-table implementation.

Default deny: a request is permitted only if a rule matches every condition.
Every check re-validates that the identity is still inside its time window, so
a grant that expires between execution and release stops the release.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from datetime import timedelta
from typing import Protocol

from pel_core.clock import Clock
from pel_core.policy.rules import PermitRule
from pel_core.schemas import (
    DecisionEffect,
    Obligation,
    PolicyCheck,
    PolicyDecision,
    ReasonCode,
    ReleaseFormat,
    TrustedContext,
)


class PolicyEngine(Protocol):
    """The five separate questions. Permission for one never implies another."""

    def allow_execution(self, ctx: TrustedContext, capability: str) -> PolicyDecision: ...

    def authorize_read(
        self, ctx: TrustedContext, capability: str, resource: str, operation: str
    ) -> PolicyDecision: ...

    def authorize_effect(self, ctx: TrustedContext, capability: str) -> PolicyDecision: ...

    def allow_release(
        self, ctx: TrustedContext, capability: str, resource: str, release_format: ReleaseFormat
    ) -> PolicyDecision: ...

    def allow_artifact_access(self, ctx: TrustedContext, artifact_id: str) -> PolicyDecision: ...


def _new_decision_id() -> str:
    return f"dec-{uuid.uuid4().hex}"


class StaticPolicyEngine:
    """Evaluates a fixed table of permit rules."""

    def __init__(
        self,
        rules: Iterable[PermitRule],
        *,
        policy_version: str,
        clock: Clock,
        decision_lifetime: timedelta = timedelta(seconds=30),
        id_factory: Callable[[], str] = _new_decision_id,
    ) -> None:
        self._rules = tuple(rules)
        self._policy_version = policy_version
        self._clock = clock
        self._decision_lifetime = decision_lifetime
        self._new_id = id_factory

    # --- the five checks ---------------------------------------------------

    def allow_execution(self, ctx: TrustedContext, capability: str) -> PolicyDecision:
        return self._decide(
            PolicyCheck.EXECUTION, ctx, lambda rule: capability in rule.capabilities
        )

    def authorize_read(
        self, ctx: TrustedContext, capability: str, resource: str, operation: str
    ) -> PolicyDecision:
        return self._decide(
            PolicyCheck.READ,
            ctx,
            lambda rule: (
                capability in rule.capabilities
                and resource in rule.resources
                and operation in rule.operations
            ),
        )

    def authorize_effect(self, ctx: TrustedContext, capability: str) -> PolicyDecision:
        """No rule can permit a side effect yet, so this always denies."""
        return self._decide(PolicyCheck.EFFECT, ctx, lambda rule: False)

    def allow_release(
        self, ctx: TrustedContext, capability: str, resource: str, release_format: ReleaseFormat
    ) -> PolicyDecision:
        return self._decide(
            PolicyCheck.RELEASE,
            ctx,
            lambda rule: (
                capability in rule.capabilities
                and resource in rule.resources
                and rule.output_contract is not None
                and release_format in rule.output_contract.formats
            ),
        )

    def allow_artifact_access(self, ctx: TrustedContext, artifact_id: str) -> PolicyDecision:
        """There are no artifacts yet, so this always denies."""
        return self._decide(PolicyCheck.ARTIFACT_ACCESS, ctx, lambda rule: False)

    # --- evaluation --------------------------------------------------------

    def _decide(
        self,
        check: PolicyCheck,
        ctx: TrustedContext,
        applies: Callable[[PermitRule], bool],
    ) -> PolicyDecision:
        now = self._clock()

        def deny(reason: ReasonCode) -> PolicyDecision:
            return PolicyDecision.deny(
                decision_id=self._new_id(),
                check=check,
                policy_version=self._policy_version,
                decided_at=now,
                reason=reason,
            )

        if not ctx.is_active(now):
            return deny(ReasonCode.CONTEXT_INACTIVE)

        blocked_by_device = False
        for rule in self._rules:
            if not applies(rule) or not self._principal_matches(rule, ctx):
                continue
            if rule.require_enrolled_device and not ctx.device_enrolled:
                blocked_by_device = True
                continue
            return PolicyDecision(
                decision_id=self._new_id(),
                check=check,
                effect=DecisionEffect.ALLOW,
                reason=ReasonCode.PERMITTED_BY_POLICY,
                policy_version=self._policy_version,
                policy_id=rule.id,
                decided_at=now,
                expires_at=min(now + self._decision_lifetime, ctx.expires_at),
                permitted_resources=rule.resources,
                output_contract=rule.output_contract if check is PolicyCheck.RELEASE else None,
                obligations=frozenset({Obligation.AUDIT_REQUIRED}),
            )
        if blocked_by_device:
            return deny(ReasonCode.DEVICE_NOT_ENROLLED)
        return deny(ReasonCode.NO_MATCHING_POLICY)

    @staticmethod
    def _principal_matches(rule: PermitRule, ctx: TrustedContext) -> bool:
        if not (rule.roles & ctx.roles):
            return False
        if ctx.recipient_profile not in rule.recipient_profiles:
            return False
        return rule.purpose is None or rule.purpose == ctx.purpose
