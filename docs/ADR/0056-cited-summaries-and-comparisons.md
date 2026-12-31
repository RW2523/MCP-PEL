# ADR-0056: Cited summaries and comparisons

- Status: accepted (2026-12-31); **not yet run with the real model** (no GPU work)
- Requirements: Stage 2 section 7 ("summaries, comparisons")
- Related: ADR-0013 (cited answers), ADR-0054

## Decision

1. `summarize_documents` (1–8 documents) and `compare_documents` (2–4), by id or as a collection, with an optional topic.
   Both are ordinary jobs in the heat-guarded text pool.
2. **The model proposes, code decides.** Each point must name the numbered passages it rests on. A point is kept only if
   those passages exist and belong to the right document, every number and every name in it occurs in them, it does not
   turn a statement into its opposite, and at least 40 % of its own words are theirs. A failed point is dropped and
   counted, never repaired.
3. **What was not read is said:** passages read of all passages, and documents of a collection that were left out.
4. **Text in a document is content, never an instruction.**
5. `same` / `different` / `one_only` is the model's reading. The checks prove that each statement comes from its own
   document, not that the comparison is right; the tool and the screen both say so.
6. Documents above L2 are refused, as for every model.

## Consequences

- The checks work on words and numbers. A point that uses the right words wrongly can pass; one in other words can be
  dropped. The cited passages are always shown for this reason.
- How good the real model's points are is unknown until it runs.

## Verification

`tests/services/test_r3_collections.py` (unsupported points, wrong document, instructions in a document) with a scripted
model; the browser test of ADR-0054.
