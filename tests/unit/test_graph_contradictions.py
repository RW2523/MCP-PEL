"""ADR-0046: possible contradictions between stated and denied relations, found without a model."""

from __future__ import annotations

import pytest

from pel_core.jobs.knowledge import disputes
from pel_core.knowledge import (
    Extraction,
    Relation,
    contradictions,
    grounded_triples,
    relation_key,
)

A, B = "doc-" + "a" * 32, "doc-" + "b" * 32


def rel(subject: str, predicate: str, obj: str, kind: str = "other", *, denied: bool = False,
        document: str = A) -> Relation:  # fmt: skip
    return Relation(subject, predicate, obj, document, 0, "evidence", denied, "other", kind)


@pytest.mark.parametrize(("one", "two", "kind"), [
    (rel("Maria", "works for", "Acme"), rel("maria", "worked for", "ACME", denied=True, document=B),
     "denied"),
    (rel("Board", "approves", "Plan 7"), rel("board", "rejected", "plan 7", document=B),
     "opposite"),
    (rel("Pump", "costs", "4,200 euros", "amount"), rel("Pump", "costs", "9,900 euros", "amount"),
     "different_value"),
    (rel("Audit", "starts on", "3 May", "date"), rel("Audit", "starts on", "9 June", "date"),
     "different_value"),
    (rel("Acme", "located in", "Lisbon", "place"), rel("Acme", "is located in", "Porto", "place"),
     "different_value"),
    (rel("Fund", "holds", "10 euros", "amount"), rel("Fund", "holds", "20 euros", "amount"),
     "different_value"),
])  # fmt: skip
def test_what_cannot_both_hold_is_pointed_out(one: Relation, two: Relation, kind: str) -> None:
    for order in ([one, two], [two, one]):
        found = contradictions(order)
        assert [c.kind for c in found] == [kind]
        assert {found[0].first, found[0].second} == {one, two}


@pytest.mark.parametrize("relations", [
    [rel("Maria", "works for", "Acme"), rel("Maria", "works for", "Bluefin")],  # may be both
    [rel("Pump", "costs", "4,200 euros", "amount"), rel("Pump", "costs", "4200 Euros", "amount")],
    [rel("Acme", "located in", "Lisbon", "place"),
     rel("Acme", "located in", "Lisbon Portugal", "place")],
    [rel("Acme", "located in", "Lisbon", "place"), rel("Acme", "located in", "Portugal", "place"),
     rel("Lisbon", "is in", "Portugal", "place")],  # one place inside the other
    [rel("Maria", "works for", "Acme"), rel("Bob", "works for", "Acme", denied=True)],
    [rel("Maria", "works for", "Acme", denied=True)],  # a denial alone contradicts nothing
    [rel("Maria", "works for", "Acme"), rel("Maria", "works for", "Acme", document=B)],
    [rel("Audit", "starts on", "3 May", "date"), rel("Audit", "ends on", "9 June", "date")],
    [],
])  # fmt: skip
def test_what_can_both_hold_is_left_alone(relations: list[Relation]) -> None:
    assert contradictions(relations) == []


def test_an_answer_is_disputed_only_through_the_facts_it_uses() -> None:
    stated, denied = rel("Maria", "works for", "Acme"), rel("Maria", "works for", "Acme",
                                                           denied=True, document=B)  # fmt: skip
    other = rel("Maria", "leads", "Bluefin")
    found = contradictions([stated, denied, other])
    assert disputes(found, [stated]) == found
    assert disputes(found, [other]) == []


def test_word_forms_of_a_relation_share_one_key() -> None:
    assert relation_key("works for") == relation_key("worked for")
    assert relation_key("located in") == relation_key("is located in")
    assert relation_key("works for") != relation_key("works with")
    assert relation_key("is") != ""


def test_a_denied_proposal_is_kept_apart_from_facts() -> None:
    proposed = Extraction.model_validate({"triples": [
        {"subject": "Maria", "subject_kind": "person", "predicate": "works for",
         "object": "Acme", "object_kind": "organization"},
        {"subject": "Bob", "subject_kind": "person", "predicate": "works for",
         "object": "Acme", "object_kind": "organization"},
        {"subject": "Bob", "subject_kind": "person", "predicate": "owns",
         "object": "Acme", "object_kind": "organization"},
    ]}, strict=False)  # fmt: skip
    kept = grounded_triples(proposed, "Maria no longer works for Acme. Bob works for Acme.")
    assert [(f.subject, f.denied, f.evidence) for f in kept] == [
        ("Maria", True, "Maria no longer works for Acme."),
        ("Bob", False, "Bob works for Acme."),
    ]  # "Bob owns Acme": both names are in the text, nothing states it
