"""Default deny, and five checks that never imply one another."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from pel_core.policy import PermitRule, StaticPolicyEngine
from pel_core.policy.demo import DEMO_RULES, FINANCIAL_REPORTING_V1
from pel_core.schemas import (
    DecisionEffect,
    PolicyCheck,
    ReasonCode,
    RecipientProfile,
    ReleaseFormat,
    TrustedContext,
)

CAP = "compute_privately"


@pytest.fixture
def engine(clock: Any) -> StaticPolicyEngine:
    return StaticPolicyEngine(DEMO_RULES, policy_version="policy-v1", clock=clock)


@pytest.fixture
def analyst(context_fields: dict[str, Any]) -> TrustedContext:
    return TrustedContext(**context_fields)


def variant(context_fields: dict[str, Any], **overrides: Any) -> TrustedContext:
    fields: dict[str, Any] = {**context_fields, **overrides}
    return TrustedContext(**fields)


def test_an_empty_rule_table_denies_everything(clock: Any, analyst: TrustedContext) -> None:
    engine = StaticPolicyEngine((), policy_version="policy-v1", clock=clock)
    decisions = [
        engine.allow_execution(analyst, CAP),
        engine.authorize_read(analyst, CAP, "finance_db", "count"),
        engine.authorize_effect(analyst, CAP),
        engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE),
        engine.allow_artifact_access(analyst, "artifact-1"),
    ]
    assert [d.check for d in decisions] == list(PolicyCheck)
    assert all(d.effect is DecisionEffect.DENY for d in decisions)
    assert all(d.reason is ReasonCode.NO_MATCHING_POLICY for d in decisions)


def test_the_analyst_is_permitted_exactly_what_the_rule_names(
    engine: StaticPolicyEngine, analyst: TrustedContext
) -> None:
    assert engine.allow_execution(analyst, CAP).allowed
    assert engine.allow_execution(analyst, "list_capabilities").allowed
    for operation in ("calculate_average", "calculate_total", "count"):
        assert engine.authorize_read(analyst, CAP, "finance_db", operation).allowed
    assert engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE).allowed


def test_decisions_name_their_policy_and_carry_ids(
    engine: StaticPolicyEngine, analyst: TrustedContext
) -> None:
    first = engine.allow_execution(analyst, CAP)
    second = engine.allow_execution(analyst, CAP)
    assert first.policy_id == "financial_reporting_v1"
    assert first.policy_version == "policy-v1"
    assert first.decision_id != second.decision_id


@pytest.mark.parametrize(
    ("resource", "operation"),
    [
        ("finance_db", "export_rows"),
        ("finance_db", "select"),
        ("hr_db", "count"),
        ("finance_db; DROP", "count"),
        ("", ""),
    ],
)
def test_reads_outside_the_rule_are_denied(
    engine: StaticPolicyEngine, analyst: TrustedContext, resource: str, operation: str
) -> None:
    assert not engine.authorize_read(analyst, CAP, resource, operation).allowed


@pytest.mark.parametrize(
    "release_format", [f for f in ReleaseFormat if f is not ReleaseFormat.AGGREGATE]
)
def test_only_aggregates_may_be_released(
    engine: StaticPolicyEngine, analyst: TrustedContext, release_format: ReleaseFormat
) -> None:
    assert not engine.allow_release(analyst, CAP, "finance_db", release_format).allowed


def test_no_rule_permits_a_full_record() -> None:
    for rule in DEMO_RULES:
        if rule.output_contract is not None:
            assert ReleaseFormat.FULL_RECORD not in rule.output_contract.formats
            assert ReleaseFormat.FIELD_PROJECTION not in rule.output_contract.formats


def test_effects_and_artifacts_are_always_denied(
    engine: StaticPolicyEngine, analyst: TrustedContext
) -> None:
    assert not engine.authorize_effect(analyst, CAP).allowed
    assert not engine.allow_artifact_access(analyst, "artifact-1").allowed


def test_discovery_permission_does_not_imply_read_or_release(
    engine: StaticPolicyEngine, context_fields: dict[str, Any]
) -> None:
    employee = variant(context_fields, roles=frozenset({"employee"}), purpose=None, grant_id=None)
    assert engine.allow_execution(employee, "list_capabilities").allowed
    assert not engine.allow_execution(employee, CAP).allowed
    assert not engine.authorize_read(employee, CAP, "finance_db", "count").allowed
    assert not engine.allow_release(employee, CAP, "finance_db", ReleaseFormat.AGGREGATE).allowed
    assert not engine.authorize_read(employee, "list_capabilities", "finance_db", "count").allowed


@pytest.mark.parametrize(
    "overrides",
    [
        {"roles": frozenset({"employee"})},
        {"roles": frozenset({"hr_admin"})},
        {"roles": frozenset()},
        {"purpose": "curiosity"},
        {"purpose": None, "grant_id": None},
        {"recipient_profile": RecipientProfile.MANAGED_VIEWER},
        {"recipient_profile": RecipientProfile.LOCAL_PRIVATE},
    ],
)
def test_any_mismatched_attribute_denies(
    engine: StaticPolicyEngine, context_fields: dict[str, Any], overrides: dict[str, Any]
) -> None:
    ctx = variant(context_fields, **overrides)
    assert not engine.allow_execution(ctx, CAP).allowed
    assert not engine.authorize_read(ctx, CAP, "finance_db", "count").allowed
    assert not engine.allow_release(ctx, CAP, "finance_db", ReleaseFormat.AGGREGATE).allowed


def test_role_names_are_matched_exactly(
    engine: StaticPolicyEngine, context_fields: dict[str, Any]
) -> None:
    for role in ("Financial_Analyst", "financial_analyst2", "financial"):
        assert not engine.allow_execution(
            variant(context_fields, roles=frozenset({role})), CAP
        ).allowed


def test_unenrolled_device_is_denied_everything(
    engine: StaticPolicyEngine, context_fields: dict[str, Any]
) -> None:
    ctx = variant(context_fields, device_enrolled=False)
    for decision in (
        engine.allow_execution(ctx, CAP),
        engine.allow_execution(ctx, "list_capabilities"),
        engine.authorize_read(ctx, CAP, "finance_db", "count"),
        engine.allow_release(ctx, CAP, "finance_db", ReleaseFormat.AGGREGATE),
    ):
        assert not decision.allowed
        assert decision.reason is ReasonCode.DEVICE_NOT_ENROLLED


def test_expired_or_not_yet_valid_identity_is_denied_every_check(
    engine: StaticPolicyEngine, analyst: TrustedContext, clock: Any
) -> None:
    for shift in ({"minutes": 60}, {"minutes": -61}):
        clock.advance(**shift)
        for decision in (
            engine.allow_execution(analyst, CAP),
            engine.authorize_read(analyst, CAP, "finance_db", "count"),
            engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE),
        ):
            assert decision.reason is ReasonCode.CONTEXT_INACTIVE
            assert not decision.allowed


def test_a_decision_never_outlives_the_grant(
    engine: StaticPolicyEngine, analyst: TrustedContext, clock: Any
) -> None:
    early = engine.allow_execution(analyst, CAP)
    assert early.expires_at == clock() + timedelta(seconds=30)
    clock.advance(minutes=59, seconds=50)
    late = engine.allow_execution(analyst, CAP)
    assert late.expires_at == analyst.expires_at


def test_only_the_release_decision_carries_an_output_contract(
    engine: StaticPolicyEngine, analyst: TrustedContext
) -> None:
    assert engine.allow_execution(analyst, CAP).output_contract is None
    assert engine.authorize_read(analyst, CAP, "finance_db", "count").output_contract is None
    contract = engine.allow_release(
        analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE
    ).output_contract
    assert contract == FINANCIAL_REPORTING_V1.output_contract
    assert contract is not None
    assert contract.minimum_group_size == 10


def test_a_rule_without_resources_permits_no_read(clock: Any, analyst: TrustedContext) -> None:
    rule = PermitRule(
        id="execution_only",
        roles=frozenset({"financial_analyst"}),
        capabilities=frozenset({CAP}),
        recipient_profiles=frozenset({RecipientProfile.EXTERNAL_SAFE}),
    )
    engine = StaticPolicyEngine((rule,), policy_version="policy-v1", clock=clock)
    assert engine.allow_execution(analyst, CAP).allowed
    assert not engine.authorize_read(analyst, CAP, "finance_db", "count").allowed
    assert not engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE).allowed


def test_rules_reject_unknown_fields_and_empty_role_sets() -> None:
    base: dict[str, Any] = {
        "id": "r1",
        "roles": frozenset({"employee"}),
        "capabilities": frozenset({"list_capabilities"}),
        "recipient_profiles": frozenset({RecipientProfile.EXTERNAL_SAFE}),
    }
    PermitRule(**base)
    for broken in (
        {**base, "roles": frozenset()},
        {**base, "capabilities": frozenset()},
        {**base, "recipient_profiles": frozenset()},
        {**base, "allow_all": True},
    ):
        with pytest.raises(ValueError, match="validation error"):
            PermitRule(**broken)
