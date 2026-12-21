# ADR-0016: PCAD ranking, predicate releases and digest-bound approvals (P6.3)

Status: Accepted (2026-12-21).

## Decision

1. **A lower-disclosure response form exists**: `compare_privately` answers whether a registered
   aggregate is above or below a threshold: one boolean with a receipt, never the value. Policy
   `financial_predicates_v1` (same role, purpose, resource and cohort floor as aggregates).
2. **Repeated predicates are capped**: bisection recovers a value in about 17 questions, inside the
   aggregate budget of 50. A boolean contract must set `max_predicates_per_cohort` (startup refuses
   it otherwise); the ledger counts earlier booleans for the same tenant, cohort, capability and
   operation inside the release transaction (cap 3). *Amended 2026-12-21 (owner decision R36):
   counted per tenant, not per grant, so several people or a new grant cannot pool answers.*
3. **PCAD, deterministic rules first** (`planner/pcad.py`): candidates are the validated plan and,
   when a rule finds one comparison in the request, the same plan in predicate form. Infeasible
   candidates are dropped by a policy dry run of each step (execution, read and release in that
   step's format); nothing is computed while ranking. The rest are ordered by (disclosure, latency,
   cost) on a fixed, conservative scale (predicate 1 bit, exact aggregate 32), which is a ranking
   aid, not a privacy proof. `ask` records what it considered and chose.
4. **Predicate answers use fixed wording** (no model); exact values still go through the grounded
   interpretation.
5. **Approvals: prepare → approve → commit, bound to the exact plan**. The plan digest covers the
   template id, template digest, inputs and owner. Running a gated template without an approval
   records a request (or reuses the pending one) and returns `APPROVAL_REQUIRED` with its id;
   an operator decides with `pelctl approve|deny <id> --by <name>`; the next run consumes the
   approval for exactly one job, and the gated node re-checks it (approved, unexpired, bound to this
   job) before it runs, still under current policy. A denied plan is refused.
6. **Approval authority is separate from data authority**: the gateway's role may insert only the
   request columns and mark an approval used; it has no privilege on decision columns, so it
   cannot approve or pre-approve anything.

## Consequences

- PCAD covers response forms for aggregate questions today; other capabilities join it when they
  have lower-disclosure forms with their own release contracts.
- The approval console is P8; until then operators use `pelctl approvals` and `approve`/`deny`.
