"""The P1 private computation: one fixed aggregate over the synthetic finance data.

This is a mock adapter. The data is the invented dataset held in an in-memory
SQLite database. There is exactly one SQL statement, it is a constant, and the
only values bound into it are the server-resolved tenant and an enum-checked
department. Nothing a caller sends is ever concatenated into SQL.
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
from typing import Annotated, Literal, Protocol

from pydantic import Field

from pel_core.schemas import Contract
from pel_core.settings import MockOnlyFeatureError, Settings, require_test_mode
from pel_core.synthetic import SyntheticDataset

FINANCE_RESOURCE = "finance_db"

Operation = Literal["calculate_average", "calculate_total", "count"]
AggregateField = Literal["salary_usd"]
Department = Literal["engineering", "sales", "finance", "legal"]


class AggregateParameters(Contract):
    field: AggregateField
    department: Department


class AggregateRequest(Contract):
    """The complete, closed input of ``compute_privately``."""

    operation: Operation
    resource: Literal["finance_db"]
    parameters: AggregateParameters


class CompareRequest(AggregateRequest):
    """The closed input of ``compare_privately`` (P6.3): is the aggregate above or below a
    threshold? One bit instead of the value."""

    comparison: Literal["above", "below"]
    threshold: Annotated[int, Field(ge=0, le=1_000_000_000)]


class PrivateAggregate(Contract):
    """An intermediate value. It stays inside the boundary; only the release guard and the
    disclosure ledger read it."""

    cohort_size: Annotated[int, Field(ge=0)]
    total: Annotated[int, Field(ge=0)]
    members: frozenset[str] = frozenset()
    """Opaque row keys of the cohort, for the ledger's differencing check. They identify rows
    only to someone who can read the protected table, which the gateway's roles cannot."""


class FinanceStore(Protocol):
    """Runs the one registered aggregate. Implementations take the tenant from the caller's
    TrustedContext, never from the request."""

    adapter_id: str

    def aggregate(
        self, *, tenant_id: str, field: AggregateField, department: Department
    ) -> PrivateAggregate: ...


_CREATE = """
CREATE TABLE employees (
    row_key     TEXT NOT NULL UNIQUE,
    tenant_id   TEXT NOT NULL,
    employee_id TEXT NOT NULL PRIMARY KEY,
    full_name   TEXT NOT NULL,
    department  TEXT NOT NULL,
    salary_usd  INTEGER NOT NULL,
    hire_year   INTEGER NOT NULL
)
"""
_INSERT = "INSERT INTO employees VALUES (?, ?, ?, ?, ?, ?, ?)"

_AGGREGATE_TEMPLATES: dict[AggregateField, str] = {
    "salary_usd": (
        "SELECT COUNT(salary_usd), COALESCE(SUM(salary_usd), 0), "
        "COALESCE(GROUP_CONCAT(row_key, ','), '') "
        "FROM employees WHERE tenant_id = ? AND department = ?"
    ),
}
"""One constant statement per permitted field. There is no way to build another."""


class SyntheticFinanceStore:
    """Holds the synthetic dataset and answers the one registered aggregate. Test mode only."""

    adapter_id = "synthetic-sqlite-0.2.0"

    def __init__(self, settings: Settings, dataset: SyntheticDataset) -> None:
        require_test_mode(settings, "the synthetic finance store")
        if not settings.enable_mock_adapters:
            raise MockOnlyFeatureError("mock adapters are not enabled")
        self._lock = threading.Lock()
        self._connection = sqlite3.connect(":memory:", check_same_thread=False)
        self._connection.execute(_CREATE)
        self._connection.executemany(
            _INSERT,
            [
                (
                    secrets.token_hex(16),
                    e.tenant_id,
                    e.employee_id,
                    e.full_name,
                    e.department,
                    e.salary_usd,
                    e.hire_year,
                )
                for e in dataset.employees
            ],
        )
        self._connection.commit()
        self._connection.execute("PRAGMA query_only = ON")

    def aggregate(
        self, *, tenant_id: str, field: AggregateField, department: Department
    ) -> PrivateAggregate:
        """Count and sum one field over one department of one tenant.

        ``tenant_id`` must come from the TrustedContext, never from the request.
        """
        statement = _AGGREGATE_TEMPLATES[field]
        with self._lock:
            row = self._connection.execute(statement, (tenant_id, department)).fetchone()
        cohort_size, total, keys = row
        members = frozenset(key for key in str(keys).split(",") if key)
        return PrivateAggregate(cohort_size=int(cohort_size), total=int(total), members=members)

    def close(self) -> None:
        with self._lock:
            self._connection.close()
