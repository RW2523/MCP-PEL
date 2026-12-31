# ADR-0057: Coder test output, and deleting a graph by itself

- Status: accepted (2026-12-31)
- Requirements: Stage 2 sections 7 and 8; blueprint §10 (coder)
- Related: ADR-0023 (coder), ADR-0037 (knowledge graph)

## Decision: test output

1. The result of a coder job has `tests`: how many runs, and for the last five the outcome, the counts and the **last
   2,000 characters** of output.
2. **The label decides, not the redaction.** Output is shown only to the person whose job it is, and only if the
   repository's label may leave the Spark; otherwise only the counts are given.
3. Before the text is cut, control characters are removed and anything that looks like a credential, an e-mail address or
   a path of this machine is replaced; the result says how many parts. These are patterns. They make an accident less
   likely and prove nothing.
4. The screen shows it as plain text.

## Decision: deleting a graph

`delete_knowledge_graph` removes the graph of one's own document. The document, its passages and its file stay, and the
graph can be built again. A colleague who may only read the document gets the same refusal as for an unknown one.

## Verification

`tests/unit/test_r3_test_report.py`, `tests/services/test_r3_collections.py`, browser tests "the coder's test runs are
shown as plain text…" and "a knowledge graph is deleted by itself…".
