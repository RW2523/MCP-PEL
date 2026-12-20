"""Deterministic synthetic finance dataset.

Every record is invented. Every identifier and name carries a canary marker so
tests can prove that no individual record ever appears in a response, an
error, a progress message or a log line.
"""

from __future__ import annotations

import random
from types import MappingProxyType
from typing import Annotated

from pydantic import Field

from pel_core.schemas._base import Contract, FieldName, Identifier, sha256_hex, stable_json

CANARY_MARK = "PELCANARY"
"""Appears in every employee_id and full_name. Match it case-insensitively."""

DEFAULT_SEED = 20261220
GROUP_FLOOR = 10
"""The minimum cohort size the demo policy allows an aggregate over."""

TENANT_A = "tenant-synth-a"
TENANT_B = "tenant-synth-b"

COHORT_SIZES = MappingProxyType(
    {
        TENANT_A: MappingProxyType({"engineering": 14, "sales": 12, "finance": 11, "legal": 6}),
        TENANT_B: MappingProxyType({"engineering": 12}),
    }
)
"""``legal`` is deliberately below GROUP_FLOOR. Tenant B exists for cross-tenant tests."""

_SALARY_BANDS = MappingProxyType(
    {
        "engineering": (95_000, 185_000),
        "sales": (60_000, 140_000),
        "finance": (70_000, 150_000),
        "legal": (90_000, 190_000),
    }
)
_GIVEN_NAMES = ("Avery", "Blake", "Casey", "Devon", "Emery", "Finley", "Harper", "Jordan")


class SyntheticEmployee(Contract):
    tenant_id: Identifier
    employee_id: Identifier
    full_name: str
    department: FieldName
    salary_usd: Annotated[int, Field(gt=0)]
    hire_year: Annotated[int, Field(ge=2000, le=2026)]


class SyntheticDataset(Contract):
    seed: int
    employees: tuple[SyntheticEmployee, ...]

    def cohort(self, tenant_id: str, department: str) -> tuple[SyntheticEmployee, ...]:
        return tuple(
            e for e in self.employees if e.tenant_id == tenant_id and e.department == department
        )

    def canary_tokens(self) -> frozenset[str]:
        """Every string that identifies an individual. None may ever be released."""
        return frozenset(e.employee_id for e in self.employees) | frozenset(
            e.full_name for e in self.employees
        )

    def individual_salaries(self) -> frozenset[int]:
        """Every individual salary. Unique by construction, so a leak is detectable."""
        return frozenset(e.salary_usd for e in self.employees)

    def digest(self) -> str:
        return sha256_hex(stable_json(self.model_dump(mode="json")))


def generate(seed: int = DEFAULT_SEED) -> SyntheticDataset:
    """Build the dataset. The same seed always gives byte-identical output."""
    rng = random.Random(seed)  # noqa: S311 - reproducible fixtures, not security
    used_salaries: set[int] = set()
    employees: list[SyntheticEmployee] = []
    serial = 0
    for tenant_id, departments in COHORT_SIZES.items():
        for department, size in departments.items():
            low, high = _SALARY_BANDS[department]
            for _ in range(size):
                serial += 1
                salary = rng.randrange(low, high)
                while salary in used_salaries:
                    salary = rng.randrange(low, high)
                used_salaries.add(salary)
                employees.append(
                    SyntheticEmployee(
                        tenant_id=tenant_id,
                        employee_id=f"{CANARY_MARK}-EMP-{serial:04d}",
                        full_name=f"{rng.choice(_GIVEN_NAMES)} {CANARY_MARK.title()}-{serial:04d}",
                        department=department,
                        salary_usd=salary,
                        hire_year=rng.randrange(2005, 2027),
                    )
                )
    return SyntheticDataset(seed=seed, employees=tuple(employees))
