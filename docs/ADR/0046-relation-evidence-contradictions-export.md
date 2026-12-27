# ADR-0046: Graph relations need evidence; contradictions, cut-offs and export

Status: Accepted (2026-12-27; the owner asked for better relationship validation, contradiction
detection, cut-off indicators and an authorized export). Extends [ADR-0037](0037-w3-knowledge-graph.md).

## Context

A graph kept a triple when both names occurred in the chunk. That drops invented names, but keeps a
relation the text never states: "Present: Maria Lopez, Acme Corp" supported "Maria Lopez works for
Acme Corp". ADR-0037 listed this as a known gap. Queries that reached a limit also returned a part
without saying so (`KNOWN_ISSUES.md`).

## Decision

1. **A relation needs a sentence that states it** (`pel_core.evidence`, deterministic, no model).
   Both names occur in one sentence as whole words; the relation's own words stand between them, or
   in the passive form with "by"; nobody else is named in between, except in a list; the sentence is
   not a question, a condition or a possibility. Everything else is dropped and counted
   (`dropped`). The rule prefers losing a true fact to keeping an unstated one.
2. **The sentence is kept** with the relation (at most 300 characters, migration 0036) and shown
   wherever the relation is, so a person can judge it.
3. **A denial is kept apart.** "No longer works for" makes a `denied` relation. It is never listed as
   a fact or given to the model; it only serves to find contradictions.
4. **Graphs built before this** have no evidence. Their relations are no longer used and the graph
   is marked `outdated` until it is rebuilt.
5. **Possible contradictions** are found across the documents a person may see, from the words alone:
   one text states what another denies; opposite relations (a fixed list); two values for a relation
   that has one at a time (a fixed list, and any relation to an amount or a date). Not reported: the
   same value written differently, or a place inside another place that the facts themselves name.
   Both sentences are shown. They are called *possible*, because times and contexts differ.
6. **An answer that cites a contradicted fact is marked `disputed`.** It is not withheld: the person
   sees the answer, the mark and both sentences.
7. **Every limit says when it was reached**: `truncated` in queries and answers, and how many
   documents were only partly read into the graph.
8. **Export** (`export_knowledge_graph`): only the document's owner, one graph at a time, as a private
   JSON file with the document's label. The tool returns a handle and counts; the content opens in
   the managed viewer. People a document is shared with may query it, not export it: a copy would
   outlive the sharing.

## Consequences

- **Recall falls.** True facts phrased across sentences, with pronouns or in unusual order are dropped.
  How many real documents lose is unmeasured: the extraction prompt now asks for the text's own words,
  and that needs a run with Qwen4 on the GB10 (waits for the cooling check).
- The word lists are English. In other languages names and relation words are still checked, but
  denials, conditions and opposites are not recognised.
- An exported file outlives the document's deletion (it is the owner's file, with its own expiry).
- Tests: `tests/unit/test_relation_evidence.py`, `tests/unit/test_graph_contradictions.py`,
  `tests/services/test_w3_knowledge_graph.py`, `console/tests/workspace.spec.ts`.
