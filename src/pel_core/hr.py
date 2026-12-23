"""The HR managed view's data access (owner decision 2026-12-23; blueprint §6.2).

Connects as ``pel_hr``, which may execute ``finance.hr_records`` and ``finance.hr_departments``
and nothing else (no table access). Called only by the managed viewer after Cedar permitted
``view_hr_records``; the tenant always comes from the signed-in person, never from the request.
Synthetic data only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, text

DEPARTMENT = re.compile(r"^[a-z][a-z_]{1,39}$")
FIELDS = ("employee_id", "full_name", "department", "salary_usd", "hire_year")


@dataclass
class HrRecords:
    engine: Engine

    def departments(self, tenant_id: str) -> list[dict[str, Any]]:
        with self.engine.connect() as db:
            rows = db.execute(text("SELECT department, people FROM finance.hr_departments(:t)"),
                              {"t": tenant_id}).all()  # fmt: skip
        return [{"department": r.department, "people": int(r.people)} for r in rows]

    def records(self, tenant_id: str, department: str) -> list[dict[str, Any]] | None:
        """One department's records, or None for a malformed department name."""
        if not DEPARTMENT.fullmatch(department):
            return None
        with self.engine.connect() as db:
            query = text(
                "SELECT employee_id, full_name, department, salary_usd, hire_year "
                "FROM finance.hr_records(:t, :d)"
            )
            rows = db.execute(query, {"t": tenant_id, "d": department}).all()
        return [{name: getattr(r, name) for name in FIELDS} for r in rows]
