"""The private aggregate against PostgreSQL (real mode; synthetic data in P2).

Connects as ``pel_query``, which can execute ``finance.salary_cohort`` and nothing else: it has
no SELECT on any table, so even a bug that let arbitrary SQL through this connection could not
read an individual record. The statement is a constant; both values are bound.
"""

from __future__ import annotations

from sqlalchemy import Engine, text

from pel_core.runtime.aggregate import AggregateField, Department, PrivateAggregate

_FUNCTIONS: dict[AggregateField, str] = {
    "salary_usd": (
        "SELECT cohort_size, total, members FROM finance.salary_cohort(:tenant, :department)"
    ),
}


class PostgresFinanceStore:
    adapter_id = "postgres-finance-0.1.0"

    def __init__(self, query_engine: Engine) -> None:
        self._engine = query_engine

    def aggregate(
        self, *, tenant_id: str, field: AggregateField, department: Department
    ) -> PrivateAggregate:
        statement = text(_FUNCTIONS[field])
        with self._engine.connect() as db:
            row = db.execute(statement, {"tenant": tenant_id, "department": department}).one()
        return PrivateAggregate(
            cohort_size=int(row.cohort_size), total=int(row.total), members=frozenset(row.members)
        )
