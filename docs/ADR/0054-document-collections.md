# ADR-0054: Document collections

- Status: accepted (2026-12-31)
- Requirements: Stage 2 sections 6 and 7 ("collections"); found missing in the review of 2026-12-31
- Related: ADR-0013 (document search), ADR-0037 (knowledge graph), ADR-0019 (write authority)

## Decision

1. **A collection is a person's own named list of document ids.** Tools: `create_collection`, `update_collection`,
   `list_collections`, `delete_collection`. At most 50 collections of 200 documents each.
2. **It grants nothing.** A document can be added only if its owner sees it at that moment. Whoever uses the collection
   gets the documents that `DocumentRegistry.visible` allows **now**: one no longer shared stops counting, and the
   list says how many such there are, not which. A deleted document leaves every collection.
3. **It is never shared.** Only the same tenant, user and agent can see, use, change or delete it; anyone else gets the
   same refusal as for a collection that does not exist.
4. **It narrows, never widens.** `search_documents`, `answer_from_documents`, `answer_from_graph`, `summarize_documents`
   and `compare_documents` take a `collection_id`; the job works out the documents again when it runs.
5. Deleting a collection leaves its documents alone. Its name is private text: it is not logged or audited.

## Consequences

- Migration 0040 adds `collections` and `collection_documents` (and `document_passages`, ADR-0055).
- Documents have no names in MCP-PEL, so the screen lists them by short id, as elsewhere.

## Verification

`tests/services/test_r3_collections.py` (own, colleague, other tenant, revoked sharing, limits), browser test
"a collection is made, searched, summarised, compared and deleted, and its documents stay".
