"""Policy documents compiled to Cedar and evaluated in-process with ``cedarpy`` (ADR-0005).

Cedar's semantics are the ones the blueprint requires: no permit means deny, and any applicable
forbid beats every permit. On top of that this engine fails closed on anything unexpected: an
evaluation error, an unknown policy id in Cedar's answer, or two permits that would release under
different output contracts are all denials.

Every value that enters the generated Cedar text has already been validated against a strict
identifier pattern, and is asserted again here before it is quoted.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import cedarpy

from pel_core.clock import Clock
from pel_core.policy.documents import PolicyDocument, PolicyError, PolicySet
from pel_core.schemas import (
    DecisionEffect,
    Obligation,
    OutputContract,
    PolicyCheck,
    PolicyDecision,
    ReasonCode,
    ReleaseFormat,
    TrustedContext,
)

_SAFE = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_NO_ARTIFACT = "-"

_CONTEXT_ATTRIBUTES = {
    "device_enrolled": "Boolean",
    "recipient": "String",
    "has_purpose": "Boolean",
    "purpose": "String",
    "is_agent": "Boolean",
    "resource": "String",
    "operation": "String",
    "release_format": "String",
}

CEDAR_SCHEMA: dict[str, Any] = {
    "PEL": {
        "entityTypes": {
            "Role": {"shape": {"type": "Record", "attributes": {}}},
            "Principal": {"memberOfTypes": ["Role"], "shape": {"type": "Record", "attributes": {}}},
            "Capability": {"shape": {"type": "Record", "attributes": {}}},
        },
        "actions": {
            check.value: {
                "appliesTo": {
                    "principalTypes": ["Principal"],
                    "resourceTypes": ["Capability"],
                    "context": {
                        "type": "Record",
                        "attributes": {
                            name: {"type": kind} for name, kind in _CONTEXT_ATTRIBUTES.items()
                        },
                    },
                }
            }
            for check in PolicyCheck
        },
    }
}


def _quote(value: str) -> str:
    if not _SAFE.fullmatch(value):
        raise PolicyError("unsafe value in policy")
    return f'"{value}"'


def _strings(values: Iterable[str]) -> str:
    return "[" + ", ".join(_quote(v) for v in sorted(values)) + "]"


def _entities(kind: str, values: Iterable[str]) -> str:
    return "[" + ", ".join(f"PEL::{kind}::{_quote(v)}" for v in sorted(values)) + "]"


@dataclass(frozen=True)
class _Statement:
    document: PolicyDocument
    check: PolicyCheck
    text: str


def _permit(document: PolicyDocument, check: PolicyCheck) -> str:
    conditions = [
        f"principal in {_entities('Role', document.roles)}",
        f"{_entities('Capability', document.capabilities)}.contains(resource)",
        f"{_strings(document.recipient_profiles)}.contains(context.recipient)",
    ]
    if document.require_enrolled_device:
        conditions.append("context.device_enrolled")
    if document.purpose is not None:
        conditions.append(f"context.has_purpose && context.purpose == {_quote(document.purpose)}")
    if check in (PolicyCheck.READ, PolicyCheck.RELEASE):
        conditions.append(f"{_strings(document.resources)}.contains(context.resource)")
    if check is PolicyCheck.READ:
        conditions.append(f"{_strings(document.operations)}.contains(context.operation)")
    if check is PolicyCheck.RELEASE:
        if document.disclosure is None:
            raise PolicyError("a release permit without a disclosure contract")
        formats = [f.value for f in document.disclosure.formats]
        conditions.append(f"{_strings(formats)}.contains(context.release_format)")
    return (
        f'permit (principal, action == PEL::Action::"{check.value}", resource)\n'
        f"when {{ {' && '.join(conditions)} }};"
    )


def _forbid(document: PolicyDocument, check: PolicyCheck) -> str:
    conditions = []
    if document.roles:
        conditions.append(f"principal in {_entities('Role', document.roles)}")
    if document.capabilities:
        conditions.append(f"{_entities('Capability', document.capabilities)}.contains(resource)")
    if document.agents_only:
        conditions.append("context.is_agent")
    if document.when_device_not_enrolled:
        conditions.append("!context.device_enrolled")
    condition = " && ".join(conditions) or "true"
    return (
        f'forbid (principal, action == PEL::Action::"{check.value}", resource)\n'
        f"when {{ {condition} }};"
    )


def compile_policy_set(policies: PolicySet) -> tuple[_Statement, ...]:
    statements = []
    for document in policies.documents:
        render = _permit if document.effect == "permit" else _forbid
        for check in sorted(document.checks):
            statements.append(_Statement(document, check, render(document, check)))
    return tuple(statements)


@dataclass(frozen=True)
class _Outcome:
    allowed: bool
    permits: tuple[PolicyDocument, ...]
    forbids: tuple[PolicyDocument, ...]
    failed: bool


def _new_decision_id() -> str:
    return f"dec-{uuid.uuid4().hex}"


class CedarPolicyEngine:
    def __init__(
        self,
        policies: PolicySet,
        *,
        clock: Clock,
        decision_lifetime: timedelta = timedelta(seconds=30),
        id_factory: Callable[[], str] = _new_decision_id,
    ) -> None:
        self._policies = policies
        self._statements = compile_policy_set(policies)
        self._text = "\n".join(statement.text for statement in self._statements)
        validation = cedarpy.validate_policies(self._text, CEDAR_SCHEMA)
        if not validation.validation_passed:
            raise PolicyError("compiled policies do not validate against the Cedar schema")
        self._policy_set = cedarpy.PolicySet.from_str(self._text)
        self._clock = clock
        self._decision_lifetime = decision_lifetime
        self._new_id = id_factory

    @property
    def version(self) -> str:
        return self._policies.version

    @property
    def cedar_text(self) -> str:
        return self._text

    # --- the five checks ---------------------------------------------------

    def allow_execution(self, ctx: TrustedContext, capability: str) -> PolicyDecision:
        return self._decide(PolicyCheck.EXECUTION, ctx, capability)

    def authorize_read(
        self, ctx: TrustedContext, capability: str, resource: str, operation: str
    ) -> PolicyDecision:
        return self._decide(
            PolicyCheck.READ, ctx, capability, resource=resource, operation=operation
        )

    def authorize_effect(self, ctx: TrustedContext, capability: str) -> PolicyDecision:
        return self._decide(PolicyCheck.EFFECT, ctx, capability)

    def allow_release(
        self, ctx: TrustedContext, capability: str, resource: str, release_format: ReleaseFormat
    ) -> PolicyDecision:
        return self._decide(
            PolicyCheck.RELEASE, ctx, capability, resource=resource, release_format=release_format
        )

    def allow_artifact_access(self, ctx: TrustedContext, artifact_id: str) -> PolicyDecision:
        return self._decide(PolicyCheck.ARTIFACT_ACCESS, ctx, _NO_ARTIFACT, resource=artifact_id)

    # --- evaluation --------------------------------------------------------

    def _evaluate(
        self,
        check: PolicyCheck,
        principal: str,
        roles: frozenset[str],
        capability: str,
        context: dict[str, Any],
    ) -> _Outcome:
        entities: list[dict[str, Any]] = [
            {
                "uid": {"type": "PEL::Principal", "id": principal},
                "attrs": {},
                "parents": [{"type": "PEL::Role", "id": role} for role in sorted(roles)],
            },
            *(
                {"uid": {"type": "PEL::Role", "id": role}, "attrs": {}, "parents": []}
                for role in roles
            ),
        ]
        request = {
            "principal": {"type": "PEL::Principal", "id": principal},
            "action": {"type": "PEL::Action", "id": check.value},
            "resource": {"type": "PEL::Capability", "id": capability},
            "context": context,
        }
        result = cedarpy.is_authorized(request, self._policy_set, entities)
        permits: list[PolicyDocument] = []
        forbids: list[PolicyDocument] = []
        failed = bool(result.diagnostics.errors) or result.decision not in (
            cedarpy.Decision.Allow,
            cedarpy.Decision.Deny,
        )
        for policy_id in result.diagnostics.reasons:
            match = re.fullmatch(r"policy(\d+)", policy_id)
            if match is None or int(match.group(1)) >= len(self._statements):
                failed = True
                continue
            statement = self._statements[int(match.group(1))]
            if statement.check is not check:
                failed = True
                continue
            (permits if statement.document.effect == "permit" else forbids).append(
                statement.document
            )
        allowed = result.allowed and not failed and bool(permits) and not forbids
        return _Outcome(allowed, tuple(permits), tuple(forbids), failed)

    def _decide(
        self,
        check: PolicyCheck,
        ctx: TrustedContext,
        capability: str,
        *,
        resource: str = "",
        operation: str = "",
        release_format: ReleaseFormat | None = None,
    ) -> PolicyDecision:
        now = self._clock()

        def deny(reason: ReasonCode) -> PolicyDecision:
            return PolicyDecision.deny(
                decision_id=self._new_id(),
                check=check,
                policy_version=self.version,
                decided_at=now,
                reason=reason,
            )

        if not ctx.is_active(now):
            return deny(ReasonCode.CONTEXT_INACTIVE)
        for value in (capability, resource, operation):
            if value and not _SAFE.fullmatch(value):
                return deny(ReasonCode.NO_MATCHING_POLICY)

        context = {
            "device_enrolled": ctx.device_enrolled,
            "recipient": ctx.recipient_profile.value,
            "has_purpose": ctx.purpose is not None,
            "purpose": ctx.purpose or "",
            "is_agent": ctx.agent_id is not None,
            "resource": resource,
            "operation": operation,
            "release_format": release_format.value if release_format else "",
        }
        outcomes = [self._evaluate(check, ctx.user_id, ctx.roles, capability, context)]
        if ctx.delegation_parent is not None:
            # Delegation intersects: the sponsor must be permitted the same thing.
            outcomes.append(
                self._evaluate(check, ctx.delegation_parent, ctx.sponsor_roles, capability, context)
            )

        forbids = [document for outcome in outcomes for document in outcome.forbids]
        if forbids:
            return deny(min(forbids, key=lambda document: document.id).reason)
        if any(outcome.failed for outcome in outcomes):
            return deny(ReasonCode.GUARD_UNAVAILABLE)
        if not all(outcome.allowed for outcome in outcomes):
            return deny(ReasonCode.NO_MATCHING_POLICY)

        permits = sorted(
            {d.id: d for o in outcomes for d in o.permits}.values(), key=lambda d: d.id
        )
        contract: OutputContract | None = None
        if check is PolicyCheck.RELEASE:
            contracts = {document.disclosure for document in permits}
            if len(contracts) != 1:
                return deny(ReasonCode.GUARD_UNAVAILABLE)  # ambiguous: fail closed
            contract = contracts.pop()
        resources: frozenset[str] = frozenset()
        if check in (PolicyCheck.READ, PolicyCheck.RELEASE):
            resources = frozenset({resource})
        obligations = {Obligation.AUDIT_REQUIRED}
        if contract is not None:
            obligations |= {Obligation.CUMULATIVE_DISCLOSURE_CHECK, Obligation.RECEIPT_REQUIRED}
        return PolicyDecision(
            decision_id=self._new_id(),
            check=check,
            effect=DecisionEffect.ALLOW,
            reason=ReasonCode.PERMITTED_BY_POLICY,
            policy_version=self.version,
            policy_id=permits[0].id,
            decided_at=now,
            expires_at=min(now + self._decision_lifetime, ctx.expires_at),
            permitted_resources=resources,
            output_contract=contract,
            obligations=frozenset(obligations),
        )
