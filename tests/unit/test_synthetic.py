"""The synthetic dataset must be reproducible and leak-detectable."""

from __future__ import annotations

from pel_core.synthetic import (
    CANARY_MARK,
    COHORT_SIZES,
    DEFAULT_SEED,
    GROUP_FLOOR,
    TENANT_A,
    TENANT_B,
    generate,
)

# SHA-256 of the default synthetic dataset. A digest of invented data, not a secret.
PINNED_DIGEST = (
    "510425b8022e36cd02a74a9cbba2253d"  # pragma: allowlist secret
    "347ee7ef4e9236cdc1c091ff01662160"  # pragma: allowlist secret
)


def test_same_seed_gives_identical_data() -> None:
    assert generate() == generate()
    assert generate().digest() == generate(DEFAULT_SEED).digest()


def test_default_dataset_matches_pinned_digest() -> None:
    """Changing the generator changes every downstream expected value; make it deliberate."""
    assert generate().digest() == PINNED_DIGEST


def test_different_seed_gives_different_data() -> None:
    assert generate(1).digest() != generate(2).digest()


def test_cohort_sizes_match_the_declared_layout() -> None:
    dataset = generate()
    for tenant_id, departments in COHORT_SIZES.items():
        for department, size in departments.items():
            assert len(dataset.cohort(tenant_id, department)) == size
    assert len(dataset.employees) == sum(sum(d.values()) for d in COHORT_SIZES.values())


def test_tenant_a_has_enough_records_and_exactly_one_small_cohort() -> None:
    sizes = COHORT_SIZES[TENANT_A]
    assert sum(sizes.values()) >= 40
    assert [name for name, size in sizes.items() if size < GROUP_FLOOR] == ["legal"]
    assert all(size >= GROUP_FLOOR for name, size in sizes.items() if name != "legal")


def test_second_tenant_shares_a_department_name_for_cross_tenant_tests() -> None:
    assert "engineering" in COHORT_SIZES[TENANT_A]
    assert "engineering" in COHORT_SIZES[TENANT_B]
    dataset = generate()
    ids_a = {e.employee_id for e in dataset.employees if e.tenant_id == TENANT_A}
    ids_b = {e.employee_id for e in dataset.employees if e.tenant_id == TENANT_B}
    assert ids_a.isdisjoint(ids_b)


def test_every_identifying_string_carries_the_canary() -> None:
    dataset = generate()
    for employee in dataset.employees:
        assert CANARY_MARK in employee.employee_id.upper()
        assert CANARY_MARK in employee.full_name.upper()
    assert len(dataset.canary_tokens()) == 2 * len(dataset.employees)


def test_individual_salaries_are_unique_so_a_leak_is_detectable() -> None:
    dataset = generate()
    assert len(dataset.individual_salaries()) == len(dataset.employees)
