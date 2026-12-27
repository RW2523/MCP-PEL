# ADR-0037: W3 knowledge graph and GraphRAG

Status: Accepted (2026-12-24); the check in point 2 is replaced by [ADR-0046](0046-relation-evidence-contradictions-export.md). Owner decision (2026-12-24): the graph lives in **PostgreSQL
tables** (no graph database image). Requirements: `docs/WORKSPACE_REQUIREMENTS.md` (W3),
`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` (knowledge graphs and GraphRAG, mandatory). Reference:
NVIDIA's txt2kg playbook (`docs/references/APPLICATION_INTEGRATION_GUIDE.md`): its approach
(chunk → triples by a local model → graph → traversal plus vector retrieval → grounded answer),
not its stack.

## Context

MCP-PEL already indexes documents (P5.3): text artifacts labelled L0–L2 are chunked, embedded
with `nomic-embed-text` into Qdrant, and the PostgreSQL document registry decides who may search
them (the owner, or roles the owner shared them with, in the same tenant). `answer_from_documents`
answers with numbered excerpts and withholds an answer whose citations or numbers do not trace.
A knowledge graph adds entities and relations between them, so questions about how things
connect can follow relations across chunks and documents.

## Decision

1. **A graph belongs to an indexed document.** `build_knowledge_graph` (a job, the document's
   owner only) reads the document's text again from its artifact (the same confined readers as
   indexing), chunks it the same way, and asks Qwen4 on MCP-PEL's Ollama, chunk by chunk, for
   at most 12 triples per chunk in a closed JSON schema: subject, its kind, a short predicate,
   object, its kind. The kinds are a fixed list. Rebuilding replaces that document's graph.
2. **Deterministic checks on model output.** A triple is kept only if its subject and object
   both occur in that chunk's text (case-insensitive), the predicate is 1–4 lower-case words, and
   names are 1–120 characters. Entity names are normalised (whitespace, case) for matching. Each
   relation keeps its provenance: document and chunk. Nothing the model writes is executed.
3. **Tables** (migration 0030): `pel.kg_graphs` (one row per document: model, chunks read,
   counts, built at), `pel.kg_entities` and `pel.kg_relations`, keyed by document and tenant,
   with foreign keys to the document registry. `pel_app` reads and writes them; a graph is
   written in one transaction at the end of its job.
4. **Who sees a graph** is who may see its document, decided by the document registry at every
   query (`DocumentRegistry.visible`). A deleted document's graph is never shown, and its rows are
   deleted with it. Only documents labelled L0–L2 are indexed, so no graph comes from L3+ text.
   Entities with the same normalised name and kind are merged at query time across the documents
   the person may see; that is the only cross-document link.
5. **Three tools** (Cedar `knowledge_graph_v1`, the document roles; writes in
   `private_writes_v1`):
   - `build_knowledge_graph` (job, `llm` pool): `document_id` → entities, relations, chunks read.
   - `query_knowledge_graph` (direct): an optional entity name and depth 1–2 → the matching
     entities and the relations around them, each with document and chunk; without a name, the
     most-mentioned entities. Bounded: at most 60 entities and 120 relations.
   - `answer_from_graph` (job, `llm` pool, GraphRAG): finds the visible entities named in the
     question plus the chunks Qdrant ranks highest, gathers their relations (one hop), numbers
     facts and excerpts, and asks Qwen4 for a cited answer. The answer is withheld unless every
     citation exists and every number in it appears in a cited fact or excerpt (as
     `answer_from_documents`).
6. **The workspace** shows a Knowledge screen: the person's documents, building a graph, a graph
   view drawn by its own small SVG layout (no new package), entity search, and graph answers with
   their facts. Every call goes through the gateway as in W2.

## Consequences

- Graph quality depends on Qwen4; the grounding check removes invented names but not a wrong
  relation between two real ones. Answers cite their facts so a person can check them.
- Building a graph costs one model call per chunk (at most 64 chunks, about 50,000 characters,
  per build); a longer document is graphed up to there and says how many chunks were read.
- No graph database to install, back up or secure separately: the existing PostgreSQL backups,
  roles and audit cover it. Traversal beyond two hops is not offered.
