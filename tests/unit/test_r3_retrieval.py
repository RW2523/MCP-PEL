"""``auto`` takes a search by words as the answer only when the exact word is really there."""

from __future__ import annotations

from typing import Any, cast

import pytest

from pel_core.retrieval import Found, Passage, PassageIndex, Retriever, exact_terms

POLICY = Passage("doc-1", 0, "A hotel costs at most 180 euros. Clause TR-12 names the limit.")
NEAR = Passage("doc-2", 0, "Lodging is capped.")


class Words:
    """A word search that finds the policy for any question about hotels or limits."""

    def search(self, tenant: str, documents: Any, query: str, limit: int) -> list[Passage]:
        return [POLICY] if "hotel" in query or "limit" in query else []


def auto(query: str) -> tuple[Found, int]:
    asked = []

    def by_meaning(count: int) -> list[Passage]:
        asked.append(count)
        return [NEAR]

    found = Retriever(cast(PassageIndex, Words())).search(
        tenant_id="t", document_ids=["doc-1", "doc-2"], query=query, limit=5, vector=by_meaning
    )
    return found, len(asked)


@pytest.mark.parametrize("query", ["limit in clause TR-12", 'the hotel rule "names the limit"'])
def test_a_code_or_quote_that_is_there_needs_no_search_by_meaning(query: str) -> None:
    found, asked = auto(query)
    assert (found.strategy, found.reason, asked) == ("keyword", "exact_words", 0)


@pytest.mark.parametrize("query", ["hotel limit 966f38", 'hotel "no such phrase"', "TR-99"])
def test_a_code_or_quote_that_is_not_there_is_searched_every_way(query: str) -> None:
    found, asked = auto(query)
    assert (found.strategy, found.reason, asked) == ("hybrid", "nothing_found", 1)
    assert NEAR in [Passage(p.document_id, p.chunk, p.text) for p in found.passages]


def test_the_exact_terms_of_a_question() -> None:
    assert exact_terms('Is "Net Total" in INV-2041?') == ["net total", "inv-2041"]
    assert exact_terms("how much for a hotel in 2026") == []
