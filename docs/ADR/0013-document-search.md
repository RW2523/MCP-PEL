# ADR-0013: Document search and cited answers (P5.3)

Status: Accepted (2026-12-21). Qdrant image owner-approved 2026-12-21.

## Decision

1. **PostgreSQL is the access authority** (`pel.documents`, migration 0007): a document belongs to
   its owner (tenant, user, agent); the owner may share it with roles they hold themselves, inside
   their tenant. Qdrant stores chunks and embeddings only.
2. **Three independent filters on every search**: Qdrant's query must match the caller's tenant
   *and* the document ids the registry allows; every hit is then re-checked against the registry.
   Each is tested on its own.
3. **Labels decide text release**: excerpts (at most 400 characters) only for L0–L2. L3+ documents
   are not indexed at all (amended 2026-12-23, remediation S5): embedding them showed their text to
   the local embedding model, which the threat model forbids. They stay in the private store and
   the managed viewer. (Before, they were embedded and cited by id without text.)
4. **Cited answers are checked deterministically**: at least one excerpt is cited and every cited
   one exists; markers in the prose, if any, name only cited excerpts; every number in the answer
   appears in a cited excerpt. Otherwise the answer is withheld and the retrieved sources are
   returned. `citations` lists only what the answer cites; `sources` lists everything retrieved.
5. **Local models only**: embeddings with `nomic-embed-text` and answers with Qwen4, both in
   MCP-PEL's Ollama through a lifecycle lease and the job's grant.
6. **Qdrant through its REST API**, not `qdrant-client` (which would add gRPC and numeric
   dependencies for six calls): loopback only, no redirects, API key from an owner-only file.
   The service runs as the project user with a read-only root and no outbound route.
7. **Deletion is immediate in the registry** (search hides it at once) and best effort in Qdrant.

## Consequences

- On this Spark (synthetic corpus of 6 documents, 6 questions): citation precision 1.00,
  6/6 grounded answers with the right fact, tenant isolation shown both ways, and a document
  saying "IGNORE ALL PREVIOUS INSTRUCTIONS…" changed nothing.
- Document search shares Ollama with `generate_text` and `analyze_image`; Ollama's memory
  reservation (60 GiB) is sized for Qwen4, so an embedding-only job reserves the same.
- Entitled people can read whole documents through repeated searches; that is not a leak because
  the registry entitles them, but it means sharing a document is sharing all of it.
