"""Policy documents and the Cedar engine: default deny, forbid wins, five separate checks."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import POLICY_DIR

from pel_core.policy import (
    CedarPolicyEngine,
    PolicyDocument,
    PolicyError,
    PolicySet,
    load_policy_set,
)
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
def engine(clock: Any, policies: PolicySet) -> CedarPolicyEngine:
    return CedarPolicyEngine(policies, clock=clock)


@pytest.fixture
def analyst(context_fields: dict[str, Any]) -> TrustedContext:
    return TrustedContext(**context_fields)


def variant(context_fields: dict[str, Any], **overrides: Any) -> TrustedContext:
    fields: dict[str, Any] = {**context_fields, **overrides}
    return TrustedContext(**fields)


def document(policies: PolicySet, document_id: str, **overrides: Any) -> PolicyDocument:
    fields: dict[str, Any] = {**policies.by_id(document_id).model_dump(), **overrides}
    return PolicyDocument.model_validate(fields, strict=False)


# --- loading -----------------------------------------------------------------


def test_the_repository_policy_set_loads_and_has_a_stable_version(policies: PolicySet) -> None:
    assert [d.id for d in policies.documents] == [
        "access_requests_v1",  # F1 (ADR-0033)
        "baseline_agents_no_data_v1",
        "baseline_unenrolled_device_v1",
        "capability_discovery_v1",
        "computer_automation_v1",  # N1 (ADR-0048)
        "document_analysis_v1",  # F1 (ADR-0033)
        "egress_tools_v1",
        "financial_predicates_v1",
        "financial_reporting_v1",
        "forecasts_v1",
        "hr_records_v1",  # the HR managed view (owner decision 2026-12-23)
        "inference_backends_v1",  # F2 (ADR-0034)
        "knowledge_graph_v1",  # W3 (ADR-0037)
        "live_vision_v1",
        "local_image_generation_v1",
        "local_inference_v1",
        "local_video_generation_v1",  # W3 (ADR-0038)
        "local_vision_v1",
        "managed_viewer_listing_v1",
        "managed_viewer_v1",
        "managed_viewer_vision_v1",
        "mock_jobs_v1",
        "model_suites_v1",  # F2 (ADR-0034)
        "operator_console_v1",
        "presentations_v1",
        "private_agents_v1",
        "private_apis_v1",  # ADR-0052
        "private_artifacts_v1",
        "private_assistant_v1",
        "private_code_v1",
        "private_documents_v1",
        "private_workflows_v1",
        "private_writes_v1",
        "recorded_video_v1",  # ADR-0051
        "scheduled_tasks_v1",
        "self_service_v1",  # F1 (ADR-0033)
        "speech_v1",  # A1 (ADR-0050)
        "workspace_memory_v1",  # W2 (ADR-0036)
        "workspace_preview_v1",  # ADR-0061
        "workspace_v1",  # W1 (ADR-0035)
    ]
    assert load_policy_set(POLICY_DIR).hash == policies.hash
    assert policies.version == f"pv-{policies.hash[:16]}"


def _write(directory: Path, name: str, body: str) -> None:
    (directory / f"{name}.toml").write_text(body)


_HEAD = 'id = "bad_v1"\nversion = 1\ndescription = "d"\n'
_WHO = (
    'roles = ["employee"]\ncapabilities = ["list_capabilities"]\n'
    'recipient_profiles = ["external_safe"]\n'
)


@pytest.mark.parametrize(
    "body",
    [
        "this is not toml = = =",
        'id = "x_v1"\nversion = 1\neffect = "permit"\n',  # missing fields
        _HEAD + 'effect = "allow"\nchecks = ["allow_execution"]\n',
        _HEAD + 'effect = "permit"\nchecks = ["allow_execution"]\n' + _WHO + "allow_all = true\n",
        _HEAD + 'effect = "permit"\nchecks = ["authorize_effect", "allow_execution"]\n' + _WHO,
        _HEAD
        + 'effect = "permit"\nchecks = ["allow_execution"]\n'
        + 'roles = ["employee\\" || true || \\""]\ncapabilities = ["list_capabilities"]\n'
        + 'recipient_profiles = ["external_safe"]\n',
    ],
)
def test_any_invalid_policy_file_refuses_the_whole_set(tmp_path: Path, body: str) -> None:
    for path in POLICY_DIR.glob("*.toml"):
        (tmp_path / path.name).write_text(path.read_text())
    _write(tmp_path, "bad_v1", body)
    with pytest.raises(PolicyError):
        load_policy_set(tmp_path)


def test_file_name_must_match_policy_id(tmp_path: Path) -> None:
    source = (POLICY_DIR / "capability_discovery_v1.toml").read_text()
    _write(tmp_path, "renamed_v1", source)
    with pytest.raises(PolicyError, match="does not match"):
        load_policy_set(tmp_path)


def test_empty_or_missing_directory_refuses(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        load_policy_set(tmp_path)
    with pytest.raises(PolicyError):
        load_policy_set(tmp_path / "missing")


def test_a_set_of_forbids_only_is_refused(policies: PolicySet) -> None:
    with pytest.raises(PolicyError):
        PolicySet((policies.by_id("baseline_unenrolled_device_v1"),))


@pytest.mark.parametrize(
    "overrides",
    [
        {"disclosure": None},  # release without a contract
        {"resources": set()},
        {"operations": set()},
        {"disclosure": {"formats": ["full_record"], "permitted_fields": ["value"]}},
        {
            "disclosure": {
                "formats": ["aggregate"],
                "permitted_fields": ["value"],
                "minimum_group_size": 10,
            }
        },
        {"recipient_profiles": set()},
        {"agents_only": True},
    ],
)
def test_permit_documents_must_be_complete_and_narrow(
    policies: PolicySet, overrides: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="validation error"):
        document(policies, "financial_reporting_v1", **overrides)


# --- decisions ---------------------------------------------------------------


def test_the_analyst_is_permitted_exactly_what_the_policy_names(
    engine: CedarPolicyEngine, analyst: TrustedContext
) -> None:
    assert engine.allow_execution(analyst, CAP).allowed
    assert engine.allow_execution(analyst, "list_capabilities").allowed
    for operation in ("calculate_average", "calculate_total", "count"):
        assert engine.authorize_read(analyst, CAP, "finance_db", operation).allowed
    release = engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE)
    assert release.allowed
    assert release.policy_id == "financial_reporting_v1"
    assert release.output_contract is not None
    assert release.output_contract.minimum_group_size == 10
    assert release.output_contract.max_releases_per_grant == 50
    assert "employee_id" in release.output_contract.deny_fields


def test_decisions_carry_the_policy_set_version_and_unique_ids(
    engine: CedarPolicyEngine, analyst: TrustedContext, policies: PolicySet
) -> None:
    first = engine.allow_execution(analyst, CAP)
    second = engine.allow_execution(analyst, CAP)
    assert first.policy_version == second.policy_version == policies.version
    assert first.decision_id != second.decision_id


@pytest.mark.parametrize(
    ("resource", "operation"),
    [
        ("finance_db", "export_rows"),
        ("finance_db", "select"),
        ("hr_db", "count"),
        ("finance_db; DROP", "count"),
        ('finance_db" || true || "', "count"),
        ("", ""),
    ],
)
def test_reads_outside_the_policy_are_denied(
    engine: CedarPolicyEngine, analyst: TrustedContext, resource: str, operation: str
) -> None:
    assert not engine.authorize_read(analyst, CAP, resource, operation).allowed


@pytest.mark.parametrize(
    "release_format", [f for f in ReleaseFormat if f is not ReleaseFormat.AGGREGATE]
)
def test_only_aggregates_may_be_released(
    engine: CedarPolicyEngine, analyst: TrustedContext, release_format: ReleaseFormat
) -> None:
    assert not engine.allow_release(analyst, CAP, "finance_db", release_format).allowed


def test_no_write_permit_means_no_effect_and_no_artifact_access(
    engine: CedarPolicyEngine, analyst: TrustedContext
) -> None:
    assert not engine.authorize_effect(analyst, CAP).allowed
    assert not engine.allow_artifact_access(analyst, "artifact-1").allowed


def test_discovery_permission_does_not_imply_read_or_release(
    engine: CedarPolicyEngine, context_fields: dict[str, Any]
) -> None:
    employee = variant(context_fields, roles=frozenset({"employee"}), purpose=None, grant_id=None)
    assert engine.allow_execution(employee, "list_capabilities").allowed
    assert not engine.allow_execution(employee, CAP).allowed
    assert not engine.authorize_read(employee, CAP, "finance_db", "count").allowed
    assert not engine.allow_release(employee, CAP, "finance_db", ReleaseFormat.AGGREGATE).allowed


@pytest.mark.parametrize(
    "overrides",
    [
        {"roles": frozenset({"employee"})},
        {"roles": frozenset({"hr_admin"})},
        {"roles": frozenset()},
        {"roles": frozenset({"Financial_Analyst"})},
        {"purpose": "curiosity"},
        {"purpose": None, "grant_id": None},
        {"recipient_profile": RecipientProfile.MANAGED_VIEWER},
        {"recipient_profile": RecipientProfile.LOCAL_PRIVATE},
    ],
)
def test_any_mismatched_attribute_denies(
    engine: CedarPolicyEngine, context_fields: dict[str, Any], overrides: dict[str, Any]
) -> None:
    ctx = variant(context_fields, **overrides)
    assert not engine.allow_execution(ctx, CAP).allowed
    assert not engine.authorize_read(ctx, CAP, "finance_db", "count").allowed
    assert not engine.allow_release(ctx, CAP, "finance_db", ReleaseFormat.AGGREGATE).allowed


def test_unenrolled_device_is_denied_everything_by_the_baseline_forbid(
    engine: CedarPolicyEngine, context_fields: dict[str, Any]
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


def test_forbid_overrides_a_matching_permit(
    clock: Any, context_fields: dict[str, Any], policies: PolicySet
) -> None:
    """A permit that names external agents is still beaten by the agents-no-data forbid."""
    generous = document(
        policies, "financial_reporting_v1", roles={"financial_analyst", "external_agent"}
    )
    engine = CedarPolicyEngine(
        PolicySet((generous, policies.by_id("baseline_agents_no_data_v1"))), clock=clock
    )
    agent = variant(
        context_fields,
        roles=frozenset({"external_agent"}),
        agent_id="agent-1",
        delegation_parent="user-sponsor",
        sponsor_roles=frozenset({"financial_analyst"}),
    )
    assert engine.allow_execution(agent, CAP).allowed
    read = engine.authorize_read(agent, CAP, "finance_db", "count")
    assert (read.effect, read.reason) == (DecisionEffect.DENY, ReasonCode.EXPLICIT_DENY)


def test_delegation_intersects_with_the_sponsor(
    engine: CedarPolicyEngine, context_fields: dict[str, Any]
) -> None:
    base = {"agent_id": "agent-1", "delegation_parent": "user-sponsor"}
    weak_sponsor = variant(
        context_fields,
        roles=frozenset({"external_agent"}),
        sponsor_roles=frozenset({"employee"}),
        **base,
    )
    no_sponsor_roles = variant(context_fields, roles=frozenset({"external_agent"}), **base)
    assert engine.allow_execution(weak_sponsor, "list_capabilities").allowed
    assert not engine.allow_execution(no_sponsor_roles, "list_capabilities").allowed
    # The agent cannot borrow a role it lacks from its sponsor, nor the reverse.
    strong_sponsor = variant(
        context_fields,
        roles=frozenset({"external_agent"}),
        sponsor_roles=frozenset({"financial_analyst"}),
        **base,
    )
    assert not engine.allow_execution(strong_sponsor, CAP).allowed


def test_ambiguous_release_contracts_fail_closed(
    clock: Any, analyst: TrustedContext, policies: PolicySet
) -> None:
    original = policies.by_id("financial_reporting_v1")
    stricter_contract = {**original.model_dump()["disclosure"], "minimum_group_size": 20}
    twin = document(
        policies,
        "financial_reporting_v1",
        id="financial_reporting_twin_v1",
        disclosure=stricter_contract,
    )
    engine = CedarPolicyEngine(PolicySet((original, twin)), clock=clock)
    assert engine.allow_execution(analyst, CAP).allowed
    release = engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE)
    assert (release.allowed, release.reason) == (False, ReasonCode.GUARD_UNAVAILABLE)


def test_expired_or_not_yet_valid_identity_is_denied_every_check(
    engine: CedarPolicyEngine, analyst: TrustedContext, clock: Any
) -> None:
    for shift in ({"minutes": 60}, {"minutes": -61}):
        clock.advance(**shift)
        for decision in (
            engine.allow_execution(analyst, CAP),
            engine.authorize_read(analyst, CAP, "finance_db", "count"),
            engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE),
        ):
            assert decision.reason is ReasonCode.CONTEXT_INACTIVE


def test_a_decision_never_outlives_the_grant(
    engine: CedarPolicyEngine, analyst: TrustedContext, clock: Any
) -> None:
    assert engine.allow_execution(analyst, CAP).expires_at == clock() + timedelta(seconds=30)
    clock.advance(minutes=59, seconds=50)
    assert engine.allow_execution(analyst, CAP).expires_at == analyst.expires_at


def test_only_the_release_decision_carries_an_output_contract(
    engine: CedarPolicyEngine, analyst: TrustedContext
) -> None:
    assert engine.allow_execution(analyst, CAP).output_contract is None
    assert engine.authorize_read(analyst, CAP, "finance_db", "count").output_contract is None


def test_every_check_of_the_interface_is_covered(engine: CedarPolicyEngine) -> None:
    assert {c.value for c in PolicyCheck} <= set(engine.cedar_text.replace('"', " ").split())


class _ErroredAllow:
    """What cedarpy returns when a forbid failed to evaluate and was skipped."""

    def __init__(self, reasons: list[str]) -> None:
        import cedarpy

        self.decision = cedarpy.Decision.Allow
        self.allowed = True

        class Diagnostics:
            pass

        self.diagnostics = Diagnostics()
        self.diagnostics.reasons = reasons  # type: ignore[attr-defined]
        self.diagnostics.errors = ["error while evaluating policy `policy0`"]  # type: ignore[attr-defined]


def test_an_evaluation_error_denies_even_when_cedar_says_allow(
    engine: CedarPolicyEngine, analyst: TrustedContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A forbid that errors is skipped by Cedar; the engine must not trust the resulting allow."""
    import cedarpy

    permit_index = next(
        i
        for i, s in enumerate(engine._statements)
        if s.document.id == "financial_reporting_v1" and s.check is PolicyCheck.EXECUTION
    )
    monkeypatch.setattr(
        cedarpy, "is_authorized", lambda *a, **k: _ErroredAllow([f"policy{permit_index}"])
    )
    decision = engine.allow_execution(analyst, CAP)
    assert (decision.allowed, decision.reason) == (False, ReasonCode.GUARD_UNAVAILABLE)


def test_an_unknown_policy_id_in_cedars_answer_denies(
    engine: CedarPolicyEngine, analyst: TrustedContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    import cedarpy

    result = _ErroredAllow(["policy999"])
    result.diagnostics.errors = []  # type: ignore[attr-defined]
    monkeypatch.setattr(cedarpy, "is_authorized", lambda *a, **k: result)
    assert not engine.allow_execution(analyst, CAP).allowed
