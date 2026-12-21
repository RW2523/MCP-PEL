"""The cumulative-disclosure rules (blueprint section 9.2). Pure functions; no storage.

The query family is bounded: one resource, one field, a fixed list of cohorts. Two checks run
before any release, against every earlier release in the ledger:

- **Budget.** At most ``max_releases_per_grant`` releases from one resource under one grant. A
  retry, a new session or a new token does not reset it, because it is keyed by grant.
- **Differencing.** A release over cohort N is refused if any earlier release over the same
  tenant, resource and field covered a cohort P with ``0 < |P △ N| < minimum_group_size``. Two
  such releases would let someone subtract one from the other and learn about fewer people than
  the floor allows: "the same department minus one person" and complementary cohorts are both
  this case. Identical cohorts (``P △ N`` empty) reveal nothing new and are allowed.

The differencing comparison is tenant-wide, not per user: two colluding users cannot split the
two halves of a subtraction between them. This is a heuristic control, not differential privacy.
"""

from __future__ import annotations

from collections.abc import Iterable

from pel_core.schemas import OutputContract, ReasonCode


def check_disclosure(
    *,
    members: frozenset[str],
    contract: OutputContract,
    budget_used: int,
    earlier_cohorts: Iterable[frozenset[str]],
    predicate_repeats: int | None = None,
) -> ReasonCode | None:
    """Return the reason to refuse, or None if the release may proceed. ``predicate_repeats``
    is set for a boolean release: earlier booleans about the same cohort and operation."""
    floor = contract.minimum_group_size
    budget = contract.max_releases_per_grant
    if floor is None or budget is None or not contract.cumulative_disclosure_check:
        return ReasonCode.GUARD_UNAVAILABLE
    if len(members) < floor:
        return ReasonCode.GROUP_TOO_SMALL
    if budget_used >= budget:
        return ReasonCode.BUDGET_EXHAUSTED
    if predicate_repeats is not None:
        limit = contract.max_predicates_per_cohort
        if limit is None:
            return ReasonCode.GUARD_UNAVAILABLE
        if predicate_repeats >= limit:
            return ReasonCode.BUDGET_EXHAUSTED
    for earlier in earlier_cohorts:
        difference = len(earlier ^ members)
        if 0 < difference < floor:
            return ReasonCode.DIFFERENCING_RISK
    return None
