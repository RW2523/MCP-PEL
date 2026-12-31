"""Finding passages: keyword, vector, graph and hybrid retrieval (ADR-0055).

- **keyword**: PostgreSQL full-text matching over the same chunks, ranked with BM25. Needs no model.
- **vector**: meaning, through the embedding model and Qdrant.
- **graph**: the chunks that state a relation about a name in the question (ADR-0037, ADR-0046).
- **hybrid**: several of them, joined by reciprocal rank fusion.

``choose`` picks one by fixed rules; no model decides. Whichever is used, the caller passes the
documents the person may see (``DocumentRegistry.visible``), and nothing outside them is read.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import Engine, text

from pel_core.knowledge import GraphStore

Strategy = Literal["keyword", "vector", "graph", "hybrid"]
STRATEGIES: tuple[str, ...] = Strategy.__args__  # type: ignore[attr-defined]
REASONS = ("asked_for", "exact_words", "names_in_graph", "general", "model_unavailable",
           "nothing_found")  # fmt: skip
"""Why a strategy was used. ``nothing_found``: the first one found nothing, so another was."""
RRF_K = 60
"""The constant of reciprocal rank fusion (Cormack et al., 2009)."""
DEPTH = 20
"""How many passages each part of a hybrid search contributes."""

_ADD = text(
    "INSERT INTO pel.document_passages (document_id, tenant_id, chunk, body) "
    "VALUES (:d, :t, :c, :body)"
)
_LIVE = text(
    "SELECT 1 FROM pel.documents WHERE id = :d AND tenant_id = :t AND deleted_at IS NULL FOR SHARE"
)
"""Locks the document's row: a deletion waits for the passages, or they see it and stay out."""
_CLEAR = text("DELETE FROM pel.document_passages WHERE document_id = :d AND tenant_id = :t")
_INDEXED = text(
    "SELECT DISTINCT document_id FROM pel.document_passages "
    "WHERE tenant_id = :t AND document_id = ANY(:docs)"
)
_OF_DOCUMENT = text(
    "SELECT document_id, chunk, body FROM pel.document_passages "
    "WHERE tenant_id = :t AND document_id = :d ORDER BY chunk"
)
_AT = text(
    "SELECT document_id, chunk, body FROM pel.document_passages "
    "WHERE tenant_id = :t AND document_id = ANY(:docs) "
    "AND document_id || ':' || chunk = ANY(:places)"
)
_BM25 = text(
    """
    WITH wanted AS (
        SELECT array_agg(DISTINCT lexeme) AS words,
               replace(replace(plainto_tsquery('english', :q)::text, ' <-> ', ' | '),
                       ' & ', ' | ')::tsquery AS any_word
        FROM unnest(to_tsvector('english', :q))
    ), size AS (
        SELECT count(*)::float8 AS n, greatest(avg(length(search)), 1)::float8 AS mean
        FROM pel.document_passages WHERE tenant_id = :t AND document_id = ANY(:docs)
    ), found AS (
        SELECT p.document_id, p.chunk, length(p.search)::float8 AS words, u.lexeme,
               coalesce(cardinality(u.positions), 1)::float8 AS often
        FROM wanted w
        JOIN pel.document_passages p ON p.search @@ w.any_word
        CROSS JOIN LATERAL unnest(p.search) u
        WHERE p.tenant_id = :t AND p.document_id = ANY(:docs) AND u.lexeme = ANY(w.words)
    ), known AS (
        SELECT lexeme, count(*)::float8 AS passages FROM found GROUP BY lexeme
    ), ranked AS (
        SELECT f.document_id, f.chunk,
               sum(ln(1 + (s.n - k.passages + 0.5) / (k.passages + 0.5)) * f.often * 2.2
                   / (f.often + 1.2 * (0.25 + 0.75 * f.words / s.mean))) AS score
        FROM found f JOIN known k USING (lexeme) CROSS JOIN size s
        GROUP BY f.document_id, f.chunk
    )
    SELECT r.document_id, r.chunk, p.body, r.score FROM ranked r
    JOIN pel.document_passages p ON p.document_id = r.document_id AND p.chunk = r.chunk
    ORDER BY r.score DESC, r.document_id, r.chunk LIMIT :limit
    """
)


@dataclass(frozen=True)
class Passage:
    document_id: str
    chunk: int
    text: str
    score: float = 0.0

    @property
    def place(self) -> tuple[str, int]:
        return self.document_id, self.chunk


@dataclass(frozen=True)
class Found:
    """What a search used and why; a person sees both."""

    passages: list[Passage]
    strategy: Strategy
    used: tuple[str, ...]
    """The parts that contributed: ``keyword``, ``vector``, ``graph``."""
    reason: str


class PassageIndex:
    """The chunks of indexed documents as text, beside their vectors: for keyword search, and to
    read a document's passages in order. The rows go with their document."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def replace(self, tenant_id: str, document_id: str, chunks: Sequence[str]) -> bool:
        """False, and nothing written, when the document is gone."""
        rows = [{"d": document_id, "t": tenant_id, "c": n, "body": body.replace("\x00", "")}
                for n, body in enumerate(chunks)]  # fmt: skip
        with self._engine.begin() as db:
            if db.execute(_LIVE, {"d": document_id, "t": tenant_id}).first() is None:
                return False
            db.execute(_CLEAR, {"d": document_id, "t": tenant_id})
            if rows:
                db.execute(_ADD, rows)
        return True

    def missing(self, tenant_id: str, document_ids: Sequence[str]) -> list[str]:
        """Documents without passages here (indexed before there was a keyword index)."""
        with self._engine.connect() as db:
            present = set(db.execute(_INDEXED, {"t": tenant_id, "docs": list(document_ids)})
                          .scalars())  # fmt: skip
        return [d for d in document_ids if d not in present]

    def document(self, tenant_id: str, document_id: str) -> list[Passage]:
        """All passages of one document, in reading order."""
        with self._engine.connect() as db:
            rows = db.execute(_OF_DOCUMENT, {"t": tenant_id, "d": document_id}).all()
        return [Passage(r.document_id, r.chunk, r.body) for r in rows]

    def at(self, tenant_id: str, document_ids: Sequence[str],
           places: Sequence[tuple[str, int]]) -> list[Passage]:  # fmt: skip
        """The passages at these places, in the order given."""
        if not places or not document_ids:
            return []
        with self._engine.connect() as db:
            rows = db.execute(_AT, {"t": tenant_id, "docs": list(document_ids),
                                    "places": [f"{d}:{c}" for d, c in places]}).all()  # fmt: skip
        read = {(r.document_id, r.chunk): Passage(r.document_id, r.chunk, r.body) for r in rows}
        return [read[p] for p in dict.fromkeys(places) if p in read]

    def search(self, tenant_id: str, document_ids: Sequence[str], query: str,
               limit: int) -> list[Passage]:  # fmt: skip
        """BM25 (k1 1.2, b 0.75) over the given documents; any word of the query may match."""
        if not document_ids:
            return []
        with self._engine.connect() as db:
            rows = db.execute(_BM25, {"q": query, "t": tenant_id, "docs": list(document_ids),
                                      "limit": limit}).all()  # fmt: skip
        return [Passage(r.document_id, r.chunk, r.body, float(r.score)) for r in rows]


def fuse(rankings: Sequence[Sequence[Passage]], limit: int) -> list[Passage]:
    """Reciprocal rank fusion: only the positions count, because the scores of different searches
    cannot be compared."""
    scores: dict[tuple[str, int], float] = {}
    seen: dict[tuple[str, int], Passage] = {}
    for ranking in rankings:
        for rank, passage in enumerate(ranking, start=1):
            seen.setdefault(passage.place, passage)
            scores[passage.place] = scores.get(passage.place, 0.0) + 1 / (RRF_K + rank)
    best = sorted(scores, key=lambda place: (-scores[place], place))[:limit]
    return [Passage(*place, seen[place].text, scores[place]) for place in best]


_QUOTED = re.compile(r"[\"“«][^\"”»]{2,}[\"”»]")
_CODE = re.compile(r"\b(?=[\w./-]*\d)(?=[\w./-]*[A-Za-z])[A-Za-z0-9][\w./-]{2,}\b")
"""A word with letters and digits: an invoice, a part, a clause (``INV-2041``, ``rev3b``)."""


def exact_terms(query: str) -> list[str]:
    """What a question names literally: its quoted words and its codes, without the quotes."""
    quoted = [q[1:-1].strip() for q in _QUOTED.findall(query)]
    return [t.casefold() for t in (*quoted, *_CODE.findall(query)) if t]


def choose(query: str, names: int, vectors: bool) -> tuple[Strategy, str]:
    """The strategy for ``auto``. ``names``: how many names in the question the person's graphs
    know. ``vectors``: whether the embedding model can run now."""
    if exact_terms(query):
        return "keyword", "exact_words"
    if not vectors:
        return ("hybrid" if names else "keyword"), "model_unavailable"
    if names:
        return "hybrid", "names_in_graph"
    return "hybrid", "general"


class Retriever:
    """One search over the documents a person may see. ``vector`` is given by the job: it embeds
    the query under the job's own grant."""

    def __init__(self, passages: PassageIndex, graphs: GraphStore | None = None) -> None:
        self.passages = passages
        self._graphs = graphs

    def names(self, tenant_id: str, document_ids: Sequence[str], query: str) -> list[str]:
        if self._graphs is None:
            return []
        graphed = sorted(self._graphs.graphs(tenant_id, document_ids))
        return self._graphs.named_in(tenant_id, graphed, query)[0] if graphed else []

    def graph(self, tenant_id: str, document_ids: Sequence[str], names: Sequence[str],
              limit: int) -> list[Passage]:  # fmt: skip
        """Chunks that state something about the named entities; first those that concern more of
        them."""
        if self._graphs is None or not names:
            return []
        relations = self._graphs.relations_around(tenant_id, document_ids, names, 200)
        about: dict[tuple[str, int], set[str]] = {}
        for r in relations:
            about.setdefault((r.document_id, r.chunk), set()).update(
                n for n in (r.key[0], r.key[2]) if n in names
            )
        order = sorted(about, key=lambda place: (-len(about[place]), place))
        return self.passages.at(tenant_id, document_ids, order[:limit])

    def search(
        self, *, tenant_id: str, document_ids: Sequence[str], query: str, limit: int,
        strategy: str = "auto", vector: Callable[[int], list[Passage]] | None = None,
    ) -> Found:  # fmt: skip
        """``vector``: None when the embedding model cannot run now."""
        names = self.names(tenant_id, document_ids, query)
        chosen: Strategy
        if strategy == "auto":
            chosen, reason = choose(query, len(names), vector is not None)
        else:
            chosen, reason = strategy, "asked_for"  # type: ignore[assignment]
        found = self._run(chosen, tenant_id, document_ids, query, limit, names, vector, reason)
        if strategy != "auto" or chosen == "hybrid":
            return found
        # Passages that share only the ordinary words of a question about a code are not an answer.
        terms = exact_terms(query) if reason == "exact_words" else [""]
        if any(t in p.text.casefold() for p in found.passages for t in terms):
            return found
        return self._run("hybrid", tenant_id, document_ids, query, limit, names, vector,
                         "nothing_found")  # fmt: skip

    def _run(
        self, strategy: Strategy, tenant_id: str, document_ids: Sequence[str], query: str,
        limit: int, names: Sequence[str], vector: Callable[[int], list[Passage]] | None,
        reason: str,
    ) -> Found:  # fmt: skip
        parts: Mapping[str, Callable[[int], list[Passage]] | None] = {
            "keyword": lambda n: self.passages.search(tenant_id, document_ids, query, n),
            "vector": vector,
            "graph": (lambda n: self.graph(tenant_id, document_ids, names, n)) if names else None,
        }
        if strategy != "hybrid":
            part = parts[strategy]
            hits = part(limit) if part is not None else []
            return Found(hits, strategy, (strategy,) if hits else (), reason)
        rankings: dict[str, list[Passage]] = {}
        for name, part in parts.items():
            if part is not None and (hits := part(max(limit, DEPTH))):
                rankings[name] = hits
        return Found(fuse(list(rankings.values()), limit), strategy, tuple(rankings), reason)


def as_result(found: Found) -> dict[str, Any]:
    return {"strategy": found.strategy, "used": list(found.used), "reason": found.reason}
