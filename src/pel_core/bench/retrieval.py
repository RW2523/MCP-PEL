"""How well each retrieval strategy finds the right passage (ADR-0055).

A small synthetic company library with questions whose right passages are written down. Four kinds
of question, because the strategies are good at different ones: ``exact`` (a code or a quoted
phrase), ``words`` (the passage's own words), ``meaning`` (other words for the same thing) and
``relation`` (who or what stands in a relation to a name). Measured: the share of questions with a
right passage among the first five (hit rate) and the mean reciprocal rank among the first ten.

The questions and passages are ours and the set is small: it compares strategies with each other,
it does not predict quality on somebody's real documents.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

Place = tuple[str, int]

LIBRARY: Mapping[str, tuple[str, ...]] = {
    "travel": (
        "Staff book train tickets themselves. Flights need the written consent of the team lead "
        "before they are bought.",
        "The nightly limit for a hotel is 140 euros in Porto and 190 euros in Oslo.",
        "Meals on a trip are paid back up to 45 euros a day. Alcohol is never paid back.",
        "Claims go to the finance desk within 30 days of coming home, with a photo of each "
        "receipt.",
    ),
    "leave": (
        "Everybody has 27 days of paid leave a year. Unused days end on 31 March of the next year.",
        "Someone who is ill tells their team lead before 10 in the morning. A doctor's note is "
        "needed from the third day.",
        "New parents may stay home for 18 weeks with full pay.",
        "Clause HR-117 lets a person work from another country for at most 20 days a year.",
    ),
    "security": (
        "Laptops lock after five minutes. Passwords are never sent by email or chat.",
        "A lost phone or badge is reported to the help desk at once, also at night.",
        "Visitors wear a red badge and are never left alone in the server room.",
        "Backups are copied to the vault in Bergen every night and tested each quarter.",
    ),
    "suppliers": (
        "Norvik Paper supplies the printing paper. Contract NP-2041 ends in October.",
        "Tern Logistics delivers all parcels in the north. Karin Dahl leads Tern Logistics.",
        "Invoices from suppliers are paid 14 days after they arrive.",
        "A new supplier must be checked by the legal team before the first order.",
    ),
    "projects": (
        "Project Heron replaces the old billing system. Ivan Petrov leads Project Heron.",
        "Project Heron uses the Falcon database. The first release is planned for May.",
        "Project Sparrow opens the shop in Oslo. Mei Tanaka leads Project Sparrow.",
        "Mei Tanaka reports to Ivan Petrov. Both sit in the Porto office.",
    ),
    "canteen": (
        "The canteen is open from 11 to 2. A warm lunch costs 6 euros.",
        "Allergies are written on the menu. The kitchen never uses nuts.",
        "Fruit and coffee are free on every floor.",
        "Leftover food goes to the shelter on Bridge Street each evening.",
    ),
    "equipment": (
        "Screens are ordered with form EQ-88. Delivery takes about two weeks.",
        "Old computers are wiped and given to schools.",
        "The large printer on floor three needs toner of type TN-5400.",
        "Chairs can be adjusted; ask the building team for help with back pain.",
    ),
    "meetings": (
        "The quarterly review takes place in the first week of January, April, July and October.",
        "Minutes are shared within two days. Decisions are marked with a star.",
        "Meeting rooms are booked in the calendar and released after ten empty minutes.",
        "No meetings are held on Wednesday mornings, so that people can work without breaks.",
    ),
}
"""Document name to its passages."""

RELATIONS: tuple[tuple[str, int, str, str, str, str, str], ...] = (
    ("suppliers", 0, "Norvik Paper", "organization", "supplies", "printing paper", "product"),
    ("suppliers", 1, "Karin Dahl", "person", "leads", "Tern Logistics", "organization"),
    ("projects", 0, "Project Heron", "concept", "replaces", "old billing system", "product"),
    ("projects", 0, "Ivan Petrov", "person", "leads", "Project Heron", "concept"),
    ("projects", 1, "Project Heron", "concept", "uses", "Falcon database", "product"),
    ("projects", 2, "Mei Tanaka", "person", "leads", "Project Sparrow", "concept"),
    ("projects", 3, "Mei Tanaka", "person", "reports to", "Ivan Petrov", "person"),
)
"""What a graph build would propose for these passages; ``grounded_triples`` still checks each one
(subject, its kind, predicate, object, its kind)."""


@dataclass(frozen=True)
class Question:
    kind: str
    text: str
    right: tuple[Place, ...]


def _q(kind: str, text: str, *right: Place) -> Question:
    return Question(kind, text, right)


QUESTIONS: tuple[Question, ...] = (
    _q("exact", "What does clause HR-117 allow?", ("leave", 3)),
    _q("exact", "When does contract NP-2041 end?", ("suppliers", 0)),
    _q("exact", "Which printer takes TN-5400?", ("equipment", 2)),
    _q("exact", "What is form EQ-88 for?", ("equipment", 0)),
    _q("exact", 'Where does it say "never left alone"?', ("security", 2)),
    _q("exact", 'Find "marked with a star"', ("meetings", 1)),
    _q("words", "nightly hotel limit in Oslo", ("travel", 1)),
    _q("words", "How many days of paid leave are there in a year?", ("leave", 0)),
    _q("words", "How are laptops locked?", ("security", 0)),
    _q("words", "When are supplier invoices paid?", ("suppliers", 2)),
    _q("words", "What does a warm lunch cost in the canteen?", ("canteen", 0)),
    _q("words", "Where are backups copied every night?", ("security", 3)),
    _q("words", "How soon are minutes shared?", ("meetings", 1)),
    _q("words", "When is the quarterly review?", ("meetings", 0)),
    _q("meaning", "How much may I spend on dinner while I am away for work?", ("travel", 2)),
    _q("meaning", "I feel sick today, what should I do?", ("leave", 1)),
    _q("meaning", "How long can a mother be off after a birth?", ("leave", 2)),
    _q("meaning", "My mobile was stolen, whom do I tell?", ("security", 1)),
    _q("meaning", "Is the food safe for someone with a peanut allergy?", ("canteen", 1)),
    _q("meaning", "What happens to notebooks we no longer need?", ("equipment", 1)),
    _q("meaning", "Who has to approve a plane ticket?", ("travel", 0)),
    _q("meaning", "When can I concentrate without being interrupted?", ("meetings", 3)),
    _q("relation", "Who leads Tern Logistics?", ("suppliers", 1)),
    _q("relation", "Which database does Project Heron use?", ("projects", 1)),
    _q("relation", "What does Norvik Paper supply?", ("suppliers", 0)),
    _q("relation", "Who leads Project Sparrow?", ("projects", 2)),
    _q("relation", "Whom does Mei Tanaka report to?", ("projects", 3)),
    _q("relation", "What is Ivan Petrov responsible for?", ("projects", 0)),
)

HITS_AT = 5
RANKED = 10


@dataclass(frozen=True)
class Score:
    questions: int
    hit_rate: float
    """Questions with a right passage among the first five."""
    mean_reciprocal_rank: float


def score(search: Callable[[str], Sequence[Place]],
          questions: Sequence[Question] = QUESTIONS) -> dict[str, Score]:  # fmt: skip
    """``search`` answers a question with places, best first. One score per kind, and ``all``."""
    ranks: dict[str, list[int | None]] = {}
    for q in questions:
        found = list(search(q.text))[:RANKED]
        rank = next((n for n, place in enumerate(found, start=1) if place in q.right), None)
        ranks.setdefault(q.kind, []).append(rank)
        ranks.setdefault("all", []).append(rank)
    return {
        kind: Score(
            questions=len(seen),
            hit_rate=round(sum(1 for r in seen if r and r <= HITS_AT) / len(seen), 3),
            mean_reciprocal_rank=round(sum(1 / r for r in seen if r) / len(seen), 3),
        )
        for kind, seen in ranks.items()
    }
