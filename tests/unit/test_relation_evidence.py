"""ADR-0046: two names in the same text are not evidence that they are related."""

from __future__ import annotations

import pytest

from pel_core.evidence import find_evidence, sentences, stem


@pytest.mark.parametrize(("text", "subject", "predicate", "obj"), [
    ("Maria Lopez works for Acme Corp.", "Maria Lopez", "works for", "Acme Corp"),
    ("Maria Lopez worked at Acme.", "Maria Lopez", "works at", "Acme"),
    ("Acme Corp. is located in Lisbon.", "Acme Corp", "located in", "Lisbon"),
    ("Acme's headquarters are based in Lisbon.", "Acme", "based in", "Lisbon"),
    ("Bluefin is led by Maria Lopez.", "Maria Lopez", "leads", "Bluefin"),
    ("Bluefin is led by Maria Lopez.", "Bluefin", "led by", "Maria Lopez"),
    ("The Bluefin budget is 4,200 euros and Maria Lopez leads Bluefin.",
     "Maria Lopez", "leads", "Bluefin"),
    ("Acme owns Bluefin, Orion and Vega.", "Acme", "owns", "Vega"),
    ("The pump\ncosts 4,200 euros.", "pump", "costs", "4,200 euros"),
    ("Lisbon is in Portugal.", "Lisbon", "is in", "Portugal"),
    ("Dr. Maria Lopez leads Bluefin.", "Maria Lopez", "leads", "Bluefin"),
    ("Tokyo hosts the summit. TOKYO is big.", "tokyo", "hosts", "Summit"),
])  # fmt: skip
def test_a_stated_relation_is_found_with_its_sentence(
    text: str, subject: str, predicate: str, obj: str
) -> None:
    found = find_evidence(text, subject, predicate, obj)
    assert found is not None
    assert not found.denied
    assert found.sentence in " ".join(text.split())


@pytest.mark.parametrize(("text", "subject", "predicate", "obj"), [
    # both names are there, the relation is not
    ("Maria Lopez met Acme Corp in Lisbon.", "Maria Lopez", "works for", "Acme Corp"),
    ("Present: Maria Lopez, Acme Corp, Bob Reed.", "Maria Lopez", "works for", "Acme Corp"),
    ("Maria Lopez spoke. Acme Corp works for the city.", "Maria Lopez", "works for", "Acme Corp"),
    # the relation belongs to someone else
    ("Maria works for Acme and Bob leads Bluefin.", "Maria", "leads", "Bluefin"),
    ("Maria leads Bluefin and Bob manages Orion.", "Maria", "leads", "Orion"),
    ("Maria leads Bluefin while Bob runs Orion.", "Maria", "leads", "Orion"),
    # the wrong way round
    ("Maria leads Bluefin.", "Bluefin", "leads", "Maria"),
    ("Bluefin is led by Maria.", "Bluefin", "leads", "Maria"),
    # not asserted
    ("If Maria leads Bluefin, costs fall.", "Maria", "leads", "Bluefin"),
    ("Does Maria lead Bluefin?", "Maria", "leads", "Bluefin"),
    ("Maria may lead Bluefin.", "Maria", "leads", "Bluefin"),
    ("Acme plans to buy Bluefin.", "Acme", "buys", "Bluefin"),
    # a part of a longer word is not the name
    ("Acmeville owns Bluefin.", "Acme", "owns", "Bluefin"),
])  # fmt: skip
def test_names_alone_are_not_evidence(text: str, subject: str, predicate: str, obj: str) -> None:
    assert find_evidence(text, subject, predicate, obj) is None


@pytest.mark.parametrize("text", [
    "Maria does not work for Acme.", "Maria doesn't work for Acme.",
    "Maria no longer works for Acme.", "Maria never worked for Acme.",
])  # fmt: skip
def test_a_denial_is_kept_apart(text: str) -> None:
    found = find_evidence(text, "Maria", "works for", "Acme")
    assert found is not None
    assert found.denied


def test_a_statement_wins_over_a_denial_elsewhere_in_the_text() -> None:
    text = "Maria does not work for Acme on Mondays. Maria works for Acme."
    found = find_evidence(text, "Maria", "works for", "Acme")
    assert found is not None
    assert not found.denied
    assert found.sentence == "Maria works for Acme."


def test_a_long_or_odd_text_is_bounded_and_never_an_error() -> None:
    assert find_evidence("", "a", "b", "c") is None
    assert find_evidence("!!! ??? ...", "a", "b", "c") is None
    long = "Acme owns " + "Bluefin, " * 4000 + "Vega."
    found = find_evidence(long, "Acme", "owns", "Bluefin")
    assert found is not None
    assert len(found.sentence) == 300


def test_sentences_and_stems() -> None:
    text = "Dr. Reed left. Acme Corp. is big! Is it? 4,200.50 euros"
    assert [s.text for s in sentences(text)] == [
        "Dr. Reed left.", "Acme Corp. is big!", "Is it?", "4,200.50 euros"]  # fmt: skip
    for forms in (
        ("works", "worked", "working", "work"), ("manages", "managed", "manage"),
        ("led", "leads"), ("supplies", "supplied", "supply"), ("costs", "cost"),
    ):  # fmt: skip
        assert len({stem(w) for w in forms}) == 1, forms
