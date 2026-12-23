"""HR managed record view (owner decision 2026-12-23; blueprint §6.2, demo step 1).

``finance.hr_records(tenant, department)`` returns the synthetic employee rows of one department
of one tenant, for the managed viewer only. Like ``finance.salary_cohort`` it is SECURITY DEFINER,
but executable by its own role ``pel_hr`` alone (``pel_query`` stays limited to the aggregate, so a
bug on the aggregate path still cannot read a record). The gateway calls it only
after Cedar has permitted ``view_hr_records`` (``hr_admin``, an active ``hr_case`` grant, the
managed viewer) and audits every call. ``finance.hr_departments(tenant)`` lists the departments.
"""

from __future__ import annotations

from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

UPGRADE = r"""
CREATE FUNCTION finance.hr_records(p_tenant text, p_department text)
RETURNS TABLE (employee_id text, full_name text, department text, salary_usd integer,
               hire_year integer)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT e.employee_id, e.full_name, e.department, e.salary_usd, e.hire_year
    FROM finance.employees AS e
    WHERE e.tenant_id = p_tenant AND e.department = p_department
    ORDER BY e.employee_id
    LIMIT 500
$$;

CREATE FUNCTION finance.hr_departments(p_tenant text)
RETURNS TABLE (department text, people integer)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT e.department, count(*)::integer FROM finance.employees AS e
    WHERE e.tenant_id = p_tenant GROUP BY e.department ORDER BY e.department
$$;

REVOKE ALL ON FUNCTION finance.hr_records(text, text) FROM PUBLIC;
REVOKE ALL ON FUNCTION finance.hr_departments(text) FROM PUBLIC;
GRANT USAGE ON SCHEMA finance TO pel_hr;
GRANT EXECUTE ON FUNCTION finance.hr_records(text, text) TO pel_hr;
GRANT EXECUTE ON FUNCTION finance.hr_departments(text) TO pel_hr;
"""

DOWNGRADE = r"""
REVOKE USAGE ON SCHEMA finance FROM pel_hr;
DROP FUNCTION finance.hr_departments(text);
DROP FUNCTION finance.hr_records(text, text);
"""


def upgrade() -> None:
    op.execute(UPGRADE)


def downgrade() -> None:
    op.execute(DOWNGRADE)
