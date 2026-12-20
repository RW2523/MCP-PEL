"""Input guard, release guard, the synthetic store and the capability registry."""

from __future__ import annotations

import itertools
import sqlite3
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import jsonschema
import pytest

from pel_core.errors import PelError
from pel_core.guard import MAX_ARGUMENT_BYTES, ReleaseGuard, parse_arguments
from pel_core.policy import CedarPolicyEngine, PolicySet
from pel_core.registry import CapabilityRegistry
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, COMPUTE_PRIVATELY, LIST_CAPABILITIES
from pel_core.runtime.aggregate import AggregateRequest, PrivateAggregate, SyntheticFinanceStore
from pel_core.schemas import (
    Contract,
    ErrorCode,
    OutputContract,
    PolicyDecision,
    ReasonCode,
    ReleaseFormat,
    SafeError,
    TrustedContext,
)
from pel_core.settings import MockOnlyFeatureError, PelMode, Settings
from pel_core.synthetic import COHORT_SIZES, TENANT_A, TENANT_B, SyntheticDataset, generate

OpenStore = Callable[..., SyntheticFinanceStore]
CAP = "compute_privately"


def request(
    operation: str = "calculate_average", department: str = "engineering"
) -> AggregateRequest:
    return AggregateRequest.model_validate(
        {
            "operation": operation,
            "resource": "finance_db",
            "parameters": {"field": "salary_usd", "department": department},
        }
    )


@pytest.fixture
def analyst(context_fields: dict[str, Any]) -> TrustedContext:
    return TrustedContext(**context_fields)


@pytest.fixture
def engine(clock: Any, policies: PolicySet) -> CedarPolicyEngine:
    return CedarPolicyEngine(policies, clock=clock)


@pytest.fixture
def release_decision(engine: CedarPolicyEngine, analyst: TrustedContext) -> PolicyDecision:
    return engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.AGGREGATE)


def release_error(guard: ReleaseGuard, **kwargs: Any) -> PelError:
    with pytest.raises(PelError) as caught:
        guard.release_aggregate(**kwargs)
    assert caught.value.code is ErrorCode.RELEASE_DENIED
    return caught.value


# --- input guard -----------------------------------------------------------


def test_valid_arguments_parse() -> None:
    parsed = parse_arguments(AggregateRequest, request().model_dump())
    assert parsed.parameters.department == "engineering"


def test_arguments_are_not_coerced() -> None:
    for bad in ({"operation": b"count"}, {"operation": 1}, {"operation": True}):
        with pytest.raises(PelError) as caught:
            parse_arguments(AggregateRequest, {**request().model_dump(), **bad})
        assert caught.value.code is ErrorCode.INVALID_SCHEMA


def test_oversized_arguments_are_rejected_before_parsing() -> None:
    padding = {"department": "engineering", "field": "salary_usd", "x": "y" * MAX_ARGUMENT_BYTES}
    with pytest.raises(PelError) as caught:
        parse_arguments(AggregateRequest, {**request().model_dump(), "parameters": padding})
    assert caught.value.reason is ReasonCode.INVALID_INPUT


class _FreeText(Contract):
    """A model that would accept any amount of text, to test the size limit on its own."""

    note: str


def test_size_limit_applies_even_when_the_schema_would_accept_the_input() -> None:
    overhead = len('{"note": ""}')
    fits = "y" * (MAX_ARGUMENT_BYTES - overhead)
    assert parse_arguments(_FreeText, {"note": fits}).note == fits
    for too_big in (fits + "y", "y" * 100_000, "é" * (MAX_ARGUMENT_BYTES // 2)):
        with pytest.raises(PelError) as caught:
            parse_arguments(_FreeText, {"note": too_big})
        assert caught.value.code is ErrorCode.INVALID_SCHEMA


def test_validation_errors_never_echo_the_input() -> None:
    marker = "ATTACKER-CONTROLLED-TEXT"
    with pytest.raises(PelError) as caught:
        parse_arguments(AggregateRequest, {"operation": marker, marker: marker})
    error = caught.value
    assert marker not in str(error)
    assert marker not in repr(error.args)
    assert error.__cause__ is None
    assert error.__suppress_context__ is True
    assert error.to_safe_error() == SafeError(code=ErrorCode.INVALID_SCHEMA)


# --- the published schema says exactly what the code enforces ---------------


def _candidates() -> list[Any]:
    operations = ["calculate_average", "calculate_total", "count", "export_rows", "", 1, None]
    resources = ["finance_db", "hr_db", None]
    fields = ["salary_usd", "full_name", "employee_id", "*", None]
    departments = ["engineering", "sales", "finance", "legal", "marketing", "x' OR 1=1", 3]
    built: list[Any] = [
        {"operation": o, "resource": r, "parameters": {"field": f, "department": d}}
        for o, r, f, d in itertools.product(operations, resources, fields, departments)
    ]
    good = request().model_dump()
    built += [
        {},
        {"operation": "count"},
        {**good, "role": "admin"},
        {**good, "parameters": {**good["parameters"], "tenant_id": TENANT_B}},
        {**good, "parameters": {"field": "salary_usd"}},
        {**good, "parameters": []},
        {**good, "parameters": "engineering"},
    ]
    return built


def test_published_input_schema_and_typed_model_agree_on_every_candidate() -> None:
    validator = jsonschema.Draft202012Validator(dict(COMPUTE_PRIVATELY.input_schema))
    accepted = 0
    for candidate in _candidates():
        by_schema = validator.is_valid(candidate)
        try:
            parse_arguments(AggregateRequest, candidate)
            by_model = True
        except PelError:
            by_model = False
        assert by_schema == by_model, candidate
        accepted += by_model
    assert accepted == 3 * 1 * 1 * 4


def test_list_capabilities_schema_accepts_only_an_empty_object() -> None:
    validator = jsonschema.Draft202012Validator(dict(LIST_CAPABILITIES.input_schema))
    assert validator.is_valid({})
    assert not validator.is_valid({"include_hidden": True})


def test_registry_is_closed_and_rejects_duplicates() -> None:
    registry = CapabilityRegistry(BUILTIN_CAPABILITIES)
    assert [d.name for d in registry.all()] == ["list_capabilities", "compute_privately"]
    assert registry.get("compute_privately") is COMPUTE_PRIVATELY
    assert registry.get("run_sql") is None
    assert not hasattr(registry, "register")
    with pytest.raises(ValueError, match="duplicate"):
        CapabilityRegistry((COMPUTE_PRIVATELY, COMPUTE_PRIVATELY))


def test_no_registered_capability_has_a_side_effect_or_releases_records() -> None:
    for definition in BUILTIN_CAPABILITIES:
        assert definition.side_effect == "none"
        assert ReleaseFormat.FULL_RECORD not in definition.release_formats


# --- the synthetic store ---------------------------------------------------


def test_store_refuses_to_load_outside_test_mode(
    clean_env: pytest.MonkeyPatch, dataset: SyntheticDataset
) -> None:
    with pytest.raises(MockOnlyFeatureError):
        SyntheticFinanceStore(Settings(), dataset)
    with pytest.raises(MockOnlyFeatureError):
        SyntheticFinanceStore(Settings(mode=PelMode.TEST), dataset)


def test_store_matches_the_dataset_for_every_cohort(
    open_store: OpenStore, dataset: SyntheticDataset
) -> None:
    store = open_store()
    for tenant, departments in COHORT_SIZES.items():
        for department, size in departments.items():
            result = store.aggregate(tenant_id=tenant, field="salary_usd", department=department)  # type: ignore[arg-type]
            assert result.cohort_size == size
            assert result.total == sum(e.salary_usd for e in dataset.cohort(tenant, department))


def test_store_is_scoped_to_the_given_tenant(open_store: OpenStore) -> None:
    store = open_store()
    a = store.aggregate(tenant_id=TENANT_A, field="salary_usd", department="engineering")
    b = store.aggregate(tenant_id=TENANT_B, field="salary_usd", department="engineering")
    nobody = store.aggregate(tenant_id="tenant-unknown", field="salary_usd", department="sales")
    assert (a.cohort_size, b.cohort_size) == (14, 12)
    assert a.total != b.total
    assert nobody == PrivateAggregate(cohort_size=0, total=0)


def test_store_binds_values_and_never_interpolates_them(open_store: OpenStore) -> None:
    store = open_store()
    hostile = "engineering' OR '1'='1"
    result = store.aggregate(tenant_id=hostile, field="salary_usd", department=hostile)  # type: ignore[arg-type]
    assert result.cohort_size == 0
    with pytest.raises(KeyError):
        store.aggregate(tenant_id=TENANT_A, field="full_name", department="sales")  # type: ignore[arg-type]


def test_store_is_read_only_after_loading(open_store: OpenStore) -> None:
    store = open_store()
    with pytest.raises(sqlite3.OperationalError):
        store._connection.execute("DELETE FROM employees")
    assert (
        store.aggregate(tenant_id=TENANT_A, field="salary_usd", department="sales").cohort_size
        == 12
    )


def test_default_dataset_is_the_pinned_synthetic_one(dataset: SyntheticDataset) -> None:
    assert dataset.digest() == generate().digest()


# --- release guard ---------------------------------------------------------


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("calculate_average", 100), ("calculate_total", 1200), ("count", 12)],
)
def test_release_derives_one_value_from_the_private_aggregate(
    clock: Any, release_decision: PolicyDecision, operation: str, expected: int
) -> None:
    envelope = ReleaseGuard(clock).release_aggregate(
        request=request(operation),
        computation=PrivateAggregate(cohort_size=12, total=1200),
        decision=release_decision,
    )
    assert envelope.result == {
        "department": "engineering",
        "field": "salary_usd",
        "operation": operation,
        "value": expected,
    }
    assert envelope.release.format is ReleaseFormat.AGGREGATE
    assert envelope.release.policy_id == "financial_reporting_v1"


@pytest.mark.parametrize("size", [0, 1, 2, 9])
def test_cohorts_under_the_floor_are_denied(
    clock: Any, release_decision: PolicyDecision, size: int
) -> None:
    error = release_error(
        ReleaseGuard(clock),
        request=request("count"),
        computation=PrivateAggregate(cohort_size=size, total=size * 100),
        decision=release_decision,
    )
    assert error.reason is ReasonCode.GROUP_TOO_SMALL


def test_cohort_exactly_at_the_floor_is_released(
    clock: Any, release_decision: PolicyDecision
) -> None:
    envelope = ReleaseGuard(clock).release_aggregate(
        request=request("count"),
        computation=PrivateAggregate(cohort_size=10, total=1000),
        decision=release_decision,
    )
    assert envelope.result["value"] == 10


def test_a_non_release_decision_cannot_release(
    clock: Any, engine: CedarPolicyEngine, analyst: TrustedContext
) -> None:
    computation = PrivateAggregate(cohort_size=12, total=1200)
    for decision in (
        engine.allow_execution(analyst, CAP),
        engine.authorize_read(analyst, CAP, "finance_db", "count"),
        engine.allow_release(analyst, CAP, "finance_db", ReleaseFormat.FULL_RECORD),
        engine.authorize_effect(analyst, CAP),
    ):
        error = release_error(
            ReleaseGuard(clock), request=request(), computation=computation, decision=decision
        )
        assert error.reason is ReasonCode.RELEASE_NOT_AUTHORIZED


def test_an_expired_release_decision_cannot_release(
    clock: Any, release_decision: PolicyDecision
) -> None:
    guard = ReleaseGuard(clock)
    computation = PrivateAggregate(cohort_size=12, total=1200)
    clock.advance(seconds=29)
    guard.release_aggregate(request=request(), computation=computation, decision=release_decision)
    clock.advance(seconds=1)
    error = release_error(
        guard, request=request(), computation=computation, decision=release_decision
    )
    assert error.reason is ReasonCode.RELEASE_NOT_AUTHORIZED


def _with_contract(decision: PolicyDecision, contract: OutputContract) -> PolicyDecision:
    return PolicyDecision.model_validate({**decision.model_dump(), "output_contract": contract})


def test_output_fields_outside_the_contract_are_denied(
    clock: Any, release_decision: PolicyDecision
) -> None:
    narrow = OutputContract(
        formats=frozenset({ReleaseFormat.AGGREGATE}),
        permitted_fields=frozenset({"value"}),
        minimum_group_size=10,
        max_releases_per_grant=50,
    )
    error = release_error(
        ReleaseGuard(clock),
        request=request(),
        computation=PrivateAggregate(cohort_size=12, total=1200),
        decision=_with_contract(release_decision, narrow),
    )
    assert error.reason is ReasonCode.OUTPUT_NOT_IN_CONTRACT


def test_a_contract_for_another_format_is_denied(
    clock: Any, release_decision: PolicyDecision
) -> None:
    summary_only = OutputContract(
        formats=frozenset({ReleaseFormat.SUMMARY}),
        permitted_fields=frozenset({"department", "field", "operation", "value"}),
    )
    error = release_error(
        ReleaseGuard(clock),
        request=request(),
        computation=PrivateAggregate(cohort_size=12, total=1200),
        decision=_with_contract(release_decision, summary_only),
    )
    assert error.reason is ReasonCode.OUTPUT_NOT_IN_CONTRACT


def test_a_stricter_floor_in_the_contract_is_honoured(
    clock: Any, release_decision: PolicyDecision
) -> None:
    strict = OutputContract(
        formats=frozenset({ReleaseFormat.AGGREGATE}),
        permitted_fields=frozenset({"department", "field", "operation", "value"}),
        minimum_group_size=20,
        max_releases_per_grant=50,
    )
    error = release_error(
        ReleaseGuard(clock),
        request=request(),
        computation=PrivateAggregate(cohort_size=14, total=1400),
        decision=_with_contract(release_decision, strict),
    )
    assert error.reason is ReasonCode.GROUP_TOO_SMALL


def test_release_envelope_matches_the_published_output_schema(
    clock: Any, release_decision: PolicyDecision
) -> None:
    envelope = ReleaseGuard(clock).release_aggregate(
        request=request(),
        computation=PrivateAggregate(cohort_size=12, total=1200),
        decision=release_decision,
    )
    jsonschema.Draft202012Validator(dict(COMPUTE_PRIVATELY.output_schema)).validate(
        envelope.model_dump(mode="json")
    )
    assert release_decision.expires_at is not None
    assert release_decision.expires_at - release_decision.decided_at == timedelta(seconds=30)


def test_a_denied_field_is_never_released(clock: Any, release_decision: PolicyDecision) -> None:
    """deny_fields wins even if the field is also produced; permitted and denied cannot overlap,
    so the guard is tested with a contract built without validation."""
    contract = OutputContract.model_construct(
        formats=frozenset({ReleaseFormat.AGGREGATE}),
        permitted_fields=frozenset({"department", "field", "operation", "value"}),
        deny_fields=frozenset({"value"}),
        minimum_group_size=10,
        max_releases_per_grant=50,
        cumulative_disclosure_check=True,
    )
    decision = PolicyDecision.model_construct(
        **{**dict(release_decision), "output_contract": contract}
    )
    error = release_error(
        ReleaseGuard(clock),
        request=request(),
        computation=PrivateAggregate(cohort_size=12, total=1200),
        decision=decision,
    )
    assert error.reason is ReasonCode.OUTPUT_NOT_IN_CONTRACT
