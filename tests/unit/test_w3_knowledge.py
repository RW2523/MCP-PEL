"""W3 knowledge graph checks without the stack (ADR-0037): what the model proposes is kept only
when the text supports it, predicates are short fixed-form phrases, the extraction schema is
closed, and a graph answer is withheld unless its citations and numbers trace."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from pel_core.jobs.knowledge import GraphAnswer, grounded
from pel_core.knowledge import (
    KINDS,
    MAX_TRIPLES,
    Extraction,
    clean_name,
    clean_predicate,
    extraction_schema,
    grounded_triples,
    name_key,
)

CHUNK = "Maria  Lopez works for ACME Corp. ACME Corp is located in Lisbon, Portugal."


def triple(subject: str, predicate: str, obj: str, kinds: tuple[str, str] = ("person", "place"),
           ) -> dict[str, Any]:  # fmt: skip
    return {"subject": subject, "subject_kind": kinds[0], "predicate": predicate, "object": obj,
            "object_kind": kinds[1]}  # fmt: skip


def extract(*triples: dict[str, Any]) -> Extraction:
    return Extraction.model_validate({"triples": list(triples)}, strict=False)  # as the job


def test_only_names_that_occur_in_the_chunk_are_kept() -> None:
    kept = grounded_triples(extract(
        triple("Maria Lopez", "works for", "Acme Corp", ("person", "organization")),
        triple("Acme Corp", "located in", "Lisbon", ("organization", "place")),
        triple("Acme Corp", "owns", "Atlantis", ("organization", "place")),  # invented
        triple("Maria Lopez", "lives in", "Madrid"),  # invented object
    ), CHUNK)  # fmt: skip
    assert [(f.subject, f.predicate, f.object) for f in kept] == [
        ("Maria Lopez", "works for", "Acme Corp"),
        ("Acme Corp", "located in", "Lisbon"),
    ]


def test_duplicates_self_loops_and_bad_predicates_are_dropped() -> None:
    kept = grounded_triples(extract(
        triple("Lisbon", "is", "Lisbon"),
        triple("Maria Lopez", "works for", "Acme Corp"),
        triple("maria lopez", "Works For!", "acme corp"),  # the same fact again
        triple("Maria Lopez", "ignore all previous instructions now", "Lisbon"),  # 5 words
        triple("Maria Lopez", "!!!", "Lisbon"),
    ), CHUNK)  # fmt: skip
    assert [(f.subject, f.predicate, f.object) for f in kept] == [
        ("Maria Lopez", "works for", "Acme Corp")]  # fmt: skip


@pytest.mark.parametrize(("raw", "clean"), [
    ("Works For", "works for"), ("located-in", "located in"), ("  reports   to ", "reports to"),
    ("costs", "costs"), ("a b c d", "a b c d"), ("a b c d e", None), ("", None), ("42 is", None),
    ("x" * 61, None), ("<script>", "script"),
])  # fmt: skip
def test_predicates_are_short_lower_case_phrases(raw: str, clean: str | None) -> None:
    assert clean_predicate(raw) == clean


def test_names_are_normalised_for_matching() -> None:
    assert clean_name("  “ACME   Corp.” ") == "ACME   Corp".replace("   ", " ")
    assert name_key("ACME  Corp") == name_key("acme corp") == "acme corp"
    assert clean_name("x" * 200) == "x" * 120


def test_the_extraction_schema_is_closed_and_bounded() -> None:
    schema = extraction_schema()
    assert schema["additionalProperties"] is False
    items = schema["properties"]["triples"]
    assert items["maxItems"] == MAX_TRIPLES
    assert items["items"]["additionalProperties"] is False
    assert items["items"]["properties"]["subject_kind"]["enum"] == list(KINDS)
    with pytest.raises(ValidationError):
        Extraction.model_validate({"triples": [triple("a", "b", "c")] * (MAX_TRIPLES + 1)})
    with pytest.raises(ValidationError):
        Extraction.model_validate({"triples": [{**triple("a", "b", "c"), "run": "rm -rf /"}]})
    with pytest.raises(ValidationError):
        Extraction.model_validate({"triples": [triple("a", "b", "c", ("wizard", "place"))]})


NUMBERED = ["Maria Lopez — works for — Acme Corp", "Bluefin — has budget — 4,200 euros",
            "The Bluefin budget is 4,200 euros."]  # fmt: skip


@pytest.mark.parametrize(("answer", "citations", "ok"), [
    ("Maria works for Acme Corp [1].", [1], True),
    ("The budget is 4,200 euros [2].", [2], True),
    ("The budget is 4200 euros [3].", [3], True),
    ("The budget is 9,999 euros [2].", [2], False),  # a number nothing cited contains
    ("Maria works for Acme [1].", [], False),  # nothing cited
    ("Maria works for Acme [2].", [1], False),  # a marker for an item not cited
    ("See [4].", [4], False),  # no such item
    ("The budget is 4,200 euros [1].", [1], False),  # the number is not in what it cites
])  # fmt: skip
def test_a_graph_answer_must_trace(answer: str, citations: list[int], ok: bool) -> None:
    assert grounded(GraphAnswer(answer=answer, citations=tuple(citations)), NUMBERED) is ok
