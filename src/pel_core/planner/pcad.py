"""PCAD, Policy-Constrained Adaptive Disclosure (blueprint 8; P6.3), deterministic rules first.

Among plans that already satisfy policy, prefer the one that discloses least, then the faster,
then the cheaper. Here the alternatives are response forms: when the request is a comparison
("is the average above 120,000?"), a predicate (one bit) answers it as well as the exact value.

1. ``variants`` builds the candidates: the validated plan as proposed, and, when a deterministic
   rule finds a comparison in the request, the same plan with each aggregate step replaced by its
   predicate form.
2. Infeasible candidates are dropped by a policy dry run of every step (execution, read and release
   in that step's format). Nothing is computed or released while ranking.
3. ``rank`` orders the feasible ones by (disclosure, latency, cost).

The disclosure figures are a fixed, conservative scale, not a privacy proof: a predicate releases
one bit, an exact aggregate is counted as 32 bits, a capability list as none. Cumulative leakage
across calls is the ledger's job (budgets, differencing, the per-cohort predicate cap).

Latency and cost are measurements from this Spark where they exist (final stabilization; before,
they were fixed placeholders, and cost was all zeros): p50 over MCP from docs/BENCHMARKS.md
(2026-12-21), and the memory each step reserves in the resource ledger (these three reserve
none: they run as one SQL statement). ``compare_privately`` was not measured on its own; it
takes the same path as ``compute_privately``, so it carries that figure and is marked an
estimate. Anything else gets a deliberately large estimate, so a known path always wins a tie.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from pel_core.planner.validate import PlanOutcome, ValidatedStep

DISCLOSURE_BITS = {"list_capabilities": 0, "compare_privately": 1, "compute_privately": 32}
LATENCY_SECONDS = {"list_capabilities": 0.0212, "compare_privately": 0.0282,
                   "compute_privately": 0.0282}  # fmt: skip
"""p50 over MCP on this Spark (BENCHMARKS.md, 2026-12-21)."""
LATENCY_BASIS = {"list_capabilities": "measured", "compute_privately": "measured",
                 "compare_privately": "estimate"}  # fmt: skip
COST_MIB = {"list_capabilities": 0, "compare_privately": 0, "compute_privately": 0}
"""Memory each step reserves in the resource ledger: none, measured (one SQL statement each)."""
_COMPARISON = re.compile(
    r"\b(above|over|more than|greater than|exceeds?|higher than|"
    r"below|under|less than|lower than|fewer than)\s+(?:usd\s*|\$)?(\d[\d,]{0,12})\b",
    re.IGNORECASE,
)
_BELOW = {"below", "under", "less than", "lower than", "fewer than"}


@dataclass(frozen=True)
class Candidate:
    name: str
    steps: tuple[ValidatedStep, ...]

    @property
    def disclosure(self) -> int:
        return sum(DISCLOSURE_BITS.get(s.capability, 64) for s in self.steps)

    @property
    def latency(self) -> float:
        return sum(LATENCY_SECONDS.get(s.capability, 10.0) for s in self.steps)

    @property
    def cost(self) -> int:
        return sum(COST_MIB.get(s.capability, 1024) for s in self.steps)


def comparison_in(text: str) -> tuple[str, int] | None:
    """The first comparison with a number in the request, if exactly one kind is asked."""
    found = _COMPARISON.findall(text)
    if not found:
        return None
    words = {w.lower() for w, _ in found}
    directions = {"below" if w in _BELOW else "above" for w in words}
    if len(directions) != 1:
        return None
    return directions.pop(), int(found[0][1].replace(",", ""))


def variants(outcome: PlanOutcome, request: str) -> list[Candidate]:
    candidates = [Candidate("planned", outcome.steps)]
    comparison = comparison_in(request)
    aggregates = [s for s in outcome.steps if s.capability == "compute_privately"]
    if comparison is None or not aggregates:
        return candidates
    direction, threshold = comparison
    predicate = tuple(
        ValidatedStep(
            "compare_privately",
            {**s.arguments, "comparison": direction, "threshold": threshold},
        )
        if s.capability == "compute_privately"
        else s
        for s in outcome.steps
    )
    candidates.append(Candidate("predicate", predicate))
    return candidates


def rank(
    candidates: Sequence[Candidate], allowed: Callable[[ValidatedStep], bool]
) -> tuple[Candidate | None, int]:
    """The best feasible candidate, and how many were feasible."""
    feasible = [c for c in candidates if all(allowed(step) for step in c.steps)]
    if not feasible:
        return None, 0
    return min(feasible, key=lambda c: (c.disclosure, c.latency, c.cost)), len(feasible)
