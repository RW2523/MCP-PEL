# ADR-0055: Keyword, vector, graph and hybrid retrieval

- Status: accepted (2026-12-31); **search by meaning and the full hybrid have no measured quality yet** (no GPU work)
- Requirements: Stage 2 section 7 ("retrieval selection and evaluation")
- Related: ADR-0013, ADR-0037, ADR-0046

## Decision

1. **Four strategies.** `keyword`: PostgreSQL full-text matching over the same passages, ranked with BM25, no model.
   `vector`: the embedding model and Qdrant, as before. `graph`: passages that state a relation about a name in the
   question. `hybrid`: all that apply, joined by reciprocal rank fusion (only positions count).
2. **`auto` is a fixed rule, not a model:** quoted words or a code with letters and digits → keyword; otherwise hybrid. When
   the embedding model cannot run, hybrid goes on with the other parts. If the first choice finds nothing, or
   finds passages without that code or quotation, hybrid is tried. A strategy a person asks for by name never becomes another.
3. **Every result says what was used and why** (`retrieval`), and the screen shows it.
4. **One access rule.** The job works out the visible documents first; each part searches only those, and what comes back
   is checked against them again.
5. **Passages are kept in PostgreSQL beside the vectors** (up to L2, never above). They are deleted with the document.
   Documents indexed earlier get theirs from Qdrant on first use, at most 200 per search, newest first; until all
   are done, a search by words can miss an older one.
6. **No new package.** BM25 is one SQL statement.

## Measured

A synthetic library with 28 questions (`pel_core.bench.retrieval`), on the Spark, no model:

| Strategy | Found in the first 5 | MRR@10 | Notes |
|---|---|---|---|
| keyword | 0.821 | 0.804 | exact codes and words 1.0; questions in other words only 0.375 |
| graph | 0.214 | 0.179 | questions about a relation 1.0; nothing else, as expected |
| keyword + graph | 0.821 | 0.786 | |
| vector, full hybrid | **not measured** | **not measured** | blocked until the Spark is cooled |

The low number for questions in other words is why `auto` prefers hybrid. Whether hybrid really is better than each part
is an assumption until it is measured with the real embedding model.

## Verification

`tests/services/test_r3_collections.py` (every strategy, access, deletion, old documents, measured quality).
