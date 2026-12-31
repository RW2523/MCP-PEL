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
from decimal import Decimal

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
    r"below|under|less than|lower than|fewer than)\s+(usd\s*|\$)?(\d[\d,.]*)"
    r"(?:\s?(k|m|bn|b|thousand|million|billion)\b)?",
    re.IGNORECASE,
)
_BELOW = {"below", "under", "less than", "lower than", "fewer than"}
_NUMBER = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d{1,13})(?:\.\d{1,6})?$")
_SCALE = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "million": 1_000_000,
          "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000}  # fmt: skip
_MAX_THRESHOLD = 10**13
_AFTER = re.compile(
    r"^\s*(?:$|[?!;:)\"',.](?!\d)|(?:usd|us dollars|dollars?|people|persons?|employees?|staff|"
    r"members?|workers?|colleagues)\b|(?:in|for|at|on average|and|or|per year|a year|yearly|"
    r"annually|per annum)\b)",
    re.IGNORECASE,
)
"""What may follow the number for it to be the value asked about. Anything else (years, percent,
a range, a second number) means the sentence says something this rule does not understand."""
_MONEY_OR_PEOPLE = re.compile(
    r"^\s*(?:usd|us dollars|dollars?|people|persons?|employees?|staff|members?|workers?|"
    r"colleagues)\b",
    re.IGNORECASE,
)
_ANSWER_LENGTH = re.compile(
    r"^\s*(?:words?|sentences?|lines?|characters?|letters?|paragraphs?|bullets?|bullet points?|"
    r"tokens?)\b",
    re.IGNORECASE,
)
"""A limit on the answer, not a question about a value."""
_OPEN_QUESTION = re.compile(
    r"\b(?:what(?:'s| is| are| was| were)|how (?:much|many))\b", re.IGNORECASE
)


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
    """The one comparison the request asks about, or None when there is any doubt.

    A misread number answers a different question with full confidence, so the rule fires only
    when the number can be nothing else: written in full or with a known scale ("120 thousand",
    "1.5 million"), a whole number, followed by nothing that changes its meaning, and the same
    for every comparison in the request. A limit on the answer ("in less than 50 words") is
    skipped. A request that also asks for the value itself ("what is ..., and is it above ...")
    keeps its planned form. None is always safe: the plan runs as proposed, under policy."""
    if _OPEN_QUESTION.search(text):
        return None
    asked: set[tuple[str, int]] = set()
    for match in _COMPARISON.finditer(text):
        word, currency, digits, scale = match.groups()
        rest = text[match.end() :]
        if scale is None and digits[-1] in ",.":  # the sentence's own punctuation
            digits, rest = digits[:-1], digits[-1] + rest
        if scale is None and _ANSWER_LENGTH.match(rest):
            continue
        if not _NUMBER.match(digits) or not _AFTER.match(rest):
            return None
        value = Decimal(digits.replace(",", "")) * _SCALE.get((scale or "").lower(), 1)
        if value != value.to_integral_value() or value > _MAX_THRESHOLD:
            return None
        if (
            scale is None and currency is None and re.fullmatch(r"(?:19|20)\d\d", digits)
            and not _MONEY_OR_PEOPLE.match(rest)
        ):  # fmt: skip
            return None  # it may be a year ("over 2025")
        asked.add(("below" if word.lower() in _BELOW else "above", int(value)))
    return asked.pop() if len(asked) == 1 else None


def variants(outcome: PlanOutcome, request: str) -> list[Candidate]:
    candidates = [Candidate("planned", outcome.steps)]
    comparison = comparison_in(request)
    aggregates = [s for s in outcome.steps if s.capability == "compute_privately"]
    if comparison is None or not aggregates:
        return candidates
    measures = {
        (str(s.arguments.get("operation")),
         str(dict(s.arguments.get("parameters") or {}).get("field"))) for s in aggregates
    }  # fmt: skip
    if len(measures) != 1:
        return candidates  # one threshold cannot stand for two different measures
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
