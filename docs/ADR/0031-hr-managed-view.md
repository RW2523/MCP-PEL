# ADR-0031: HR managed record view

Status: Accepted (owner decision 2026-12-23). Blueprint §6.2 (HR administrator: "authorized HR
record access via managed channel"), §9.1, §18 step 3, §21.1 and the §27 demo step 1.

## Context

Until now `hr_admin` was only refused: no channel showed an individual record to anyone. The
blueprint asks for one, for an entitled human only, and never to a model. MCP hosts may pass tool
results to their model, so MCP cannot be that channel.

## Decision

1. **Only the managed viewer.** `GET /viewer/api/hr/departments` and
   `/viewer/api/hr/records/{department}`, behind the viewer's own Keycloak client, session cookie
   and `managed_viewer` recipient profile. `view_hr_records` is never registered as an MCP tool,
   and a gateway bearer token is no viewer session.
2. **Policy `hr_records_v1`**: `hr_admin` only, with an active grant whose purpose is `hr_case`
   (issued by the owner with `pelctl issue-grant`; time-limited, revocable at once), execution and
   read checks. The policy loader refuses any other permit naming `view_hr_records`: another
   role, another recipient profile, no purpose, a release, or mixed with other capabilities.
3. **Its own database role.** `pel_hr` may execute `finance.hr_records(tenant, department)` and
   `finance.hr_departments(tenant)` only (SECURITY DEFINER, at most 500 rows, no table access).
   `pel_query` stays limited to the aggregate, so a bug on the aggregate path still cannot read a
   record. The tenant is always the signed-in person's, never the request's; a department name
   must match `^[a-z][a-z_]{1,39}$` before it reaches SQL.
4. **Every view audited** (`view_hr_records`, allowed or denied). Responses are `no-store`; the
   page keeps nothing.
5. **Fail closed.** Without the `pel_hr` role or secret, the viewer starts without the HR view.

## Setup on an existing stack

`make stack-up` (mounts the new `pg_hr` secret), `uv run python tools/stack_roles.py` (creates
`pel_hr`), then `uv run alembic upgrade head` (migration 0022). New data volumes get the role
from `deploy/postgres/init/10-roles.sh`.

## Tests

- `tests/unit/test_hr_records_policy.py`: the loader refuses every other shape of permit.
- `tests/services/test_hr_managed_view.py`: records of the person's own tenant with an `hr_case`
  grant, each view audited; nothing without a grant, after revocation, or with another purpose;
  no other role; never over MCP; each database role reaches only its own functions.
- Browser `roles.spec.ts`: the HR tab for the HR administrator, none for an analyst.

## Limits

Synthetic data only. Disk encryption and an independent security review remain mandatory before
real HR data (`docs/LIMITATIONS.md`). No export, no edit: a view only.
