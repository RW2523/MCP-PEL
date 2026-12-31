"""Knowledge graph capabilities (W3, ADR-0037; evidence, contradictions and export, ADR-0046)."""

from __future__ import annotations

from typing import Any

from pel_core.evidence import MAX_EVIDENCE
from pel_core.knowledge import KINDS, MAX_CONTRADICTIONS, MAX_ENTITIES, MAX_RELATIONS
from pel_core.registry.artifacts import ARTIFACT_ID_SCHEMA
from pel_core.registry.document_types import (
    COLLECTION_ID_SCHEMA,
    DOCUMENT_ID_SCHEMA,
)
from pel_core.registry.document_types import job_output as _job_output
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_NAME: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": 120}
_PREDICATE: dict[str, Any] = {"type": "string", "pattern": "^[a-z][a-z0-9]*( [a-z0-9]+){0,3}$",
                              "maxLength": 60}  # fmt: skip
_CHUNK: dict[str, Any] = {"type": "integer", "minimum": 0}
_COUNT: dict[str, Any] = {"type": "integer", "minimum": 0}
_FLAG: dict[str, Any] = {"type": "boolean"}
_EVIDENCE: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": MAX_EVIDENCE}
_WAIT = {"type": "integer", "minimum": 0, "maximum": 20}

BUILD_RESULT = _closed(
    {
        "document_id": DOCUMENT_ID_SCHEMA,
        "chunks_read": {"type": "integer", "minimum": 0},
        "chunks_total": {"type": "integer", "minimum": 0},
        "entities": {"type": "integer", "minimum": 0},
        "relations": {"type": "integer", "minimum": 0},
        "denied": _COUNT,
        "dropped": _COUNT,
    },
    ["document_id", "chunks_read", "chunks_total", "entities", "relations"],
)
"""``denied`` and ``dropped``, and in an answer ``evidence``, ``disputed``, ``contradictions`` and
``truncated``, are missing only from results stored before ADR-0046."""
_RELATION: dict[str, Any] = {
    "subject": _NAME, "predicate": _PREDICATE, "object": _NAME,
    "document_id": DOCUMENT_ID_SCHEMA, "chunk": _CHUNK, "evidence": _EVIDENCE,
}  # fmt: skip
RELATION = _closed(_RELATION, list(_RELATION))
_STATEMENT = _closed({**_RELATION, "denied": _FLAG}, [*_RELATION, "denied"])
CONTRADICTION = _closed(
    {
        "kind": {"type": "string", "enum": ["denied", "opposite", "different_value"]},
        "first": _STATEMENT,
        "second": _STATEMENT,
    },
    ["kind", "first", "second"],
)
GRAPH_ANSWER_RESULT = _closed(
    {
        "answer": {"type": ["string", "null"], "maxLength": 800},
        "grounded": {"type": "boolean"},
        "citations": {"type": "array", "maxItems": 10, "items": {"type": "integer", "minimum": 1}},
        "facts": {
            "type": "array",
            "maxItems": 20,
            "items": _closed(
                {
                    "n": {"type": "integer", "minimum": 1},
                    "subject": _NAME,
                    "predicate": _PREDICATE,
                    "object": _NAME,
                    "document_id": DOCUMENT_ID_SCHEMA,
                    "chunk": _CHUNK,
                    "evidence": _EVIDENCE,
                },
                ["n", "subject", "predicate", "object", "document_id", "chunk"],
            ),
        },
        "sources": {
            "type": "array",
            "maxItems": 5,
            "items": _closed(
                {
                    "n": {"type": "integer", "minimum": 1},
                    "document_id": DOCUMENT_ID_SCHEMA,
                    "chunk": _CHUNK,
                    "excerpt": {"type": "string", "maxLength": 400},
                },
                ["n", "document_id", "chunk", "excerpt"],
            ),
        },
        "disputed": _FLAG,
        "contradictions": {"type": "array", "maxItems": 5, "items": CONTRADICTION},
        "truncated": _closed(
            {"facts": _FLAG, "contradictions": _FLAG, "documents": _COUNT},
            ["facts", "contradictions", "documents"],
        ),
    },
    ["answer", "grounded", "citations", "facts", "sources"],
)

BUILD_KNOWLEDGE_GRAPH = CapabilityDefinition(
    name="build_knowledge_graph",
    version="0.2.0",
    description=(
        "Build the knowledge graph of one of your indexed documents: a local model reads it chunk "
        "by chunk, and only relations that a sentence of the text states are kept, with that "
        "sentence. Replaces the document's earlier graph. Then poll get_job_status and "
        "get_job_result."
    ),
    input_schema=_closed(
        {"document_id": DOCUMENT_ID_SCHEMA, "wait_seconds": _WAIT}, ["document_id"]
    ),
    output_schema=_job_output(BUILD_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
QUERY_KNOWLEDGE_GRAPH = CapabilityDefinition(
    name="query_knowledge_graph",
    version="0.2.0",
    description=(
        "Look up the knowledge graphs of the documents you may see: an entity and the relations "
        "around it (depth 1 or 2), or the most-mentioned entities. Each relation comes with its "
        "source sentence. Also lists possible contradictions and says if anything was cut off."
    ),
    input_schema=_closed(
        {
            "entity": {"type": "string", "minLength": 1, "maxLength": 120},
            "depth": {"type": "integer", "minimum": 1, "maximum": 2},
        },
        [],
    ),
    output_schema=_closed(
        {
            "graphs": {
                "type": "array",
                "maxItems": 200,
                "items": _closed(
                    {
                        "document_id": DOCUMENT_ID_SCHEMA,
                        "entities": {"type": "integer"},
                        "relations": {"type": "integer"},
                        "chunks_read": {"type": "integer"},
                        "chunks_total": {"type": "integer"},
                        "outdated": _FLAG,
                    },
                    [
                        "document_id",
                        "entities",
                        "relations",
                        "chunks_read",
                        "chunks_total",
                        "outdated",
                    ],
                ),
            },
            "entities": {
                "type": "array",
                "maxItems": MAX_ENTITIES,
                "items": _closed(
                    {
                        "name": _NAME,
                        "kind": {"type": "string", "enum": list(KINDS)},
                        "mentions": {"type": "integer", "minimum": 1},
                        "documents": {
                            "type": "array",
                            "maxItems": 200,
                            "items": DOCUMENT_ID_SCHEMA,
                        },
                    },
                    ["name", "kind", "mentions", "documents"],
                ),
            },
            "relations": {"type": "array", "maxItems": MAX_RELATIONS, "items": RELATION},
            "contradictions": {
                "type": "array",
                "maxItems": MAX_CONTRADICTIONS,
                "items": CONTRADICTION,
            },
            "truncated": _closed(
                {"graphs": _FLAG, "entities": _FLAG, "relations": _FLAG, "contradictions": _FLAG},
                ["graphs", "entities", "relations", "contradictions"],
            ),
        },
        ["graphs", "entities", "relations", "contradictions", "truncated"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
ANSWER_FROM_GRAPH = CapabilityDefinition(
    name="answer_from_graph",
    version="0.3.0",
    description=(
        "Answer a question from the knowledge graphs and documents you may see (GraphRAG), citing "
        "numbered facts and excerpts. Withheld if a citation or number cannot be traced; marked "
        "disputed if a cited fact is contradicted elsewhere. Says when facts were cut off."
    ),
    input_schema=_closed(
        {
            "question": {"type": "string", "minLength": 1, "maxLength": 500},
            "collection_id": COLLECTION_ID_SCHEMA,
            "wait_seconds": _WAIT,
        },
        ["question"],
    ),
    output_schema=_job_output(GRAPH_ANSWER_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
EXPORT_KNOWLEDGE_GRAPH = CapabilityDefinition(
    name="export_knowledge_graph",
    version="0.1.0",
    description=(
        "Save the whole knowledge graph of one of your own documents as a private JSON file, with "
        "source sentences and possible contradictions. The file keeps the document's label, opens "
        "in the managed viewer only, and stays when the document is deleted."
    ),
    input_schema=_closed(
        {"document_id": DOCUMENT_ID_SCHEMA,
         "ttl_days": {"type": "integer", "minimum": 1, "maximum": 30}},
        ["document_id"],
    ),
    output_schema=_closed(
        {"artifact_id": ARTIFACT_ID_SCHEMA, "document_id": DOCUMENT_ID_SCHEMA,
         "entities": _COUNT, "relations": _COUNT, "denied": _COUNT, "contradictions": _COUNT,
         "size_bytes": _COUNT, "label": {"type": "string", "enum": ["L0", "L1", "L2"]},
         "expires_at": {"type": "string", "format": "date-time", "maxLength": 40}},
        ["artifact_id", "document_id", "entities", "relations", "denied", "contradictions",
         "size_bytes", "label", "expires_at"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)  # fmt: skip
DELETE_KNOWLEDGE_GRAPH = CapabilityDefinition(
    name="delete_knowledge_graph",
    version="0.1.0",
    description=(
        "Delete the knowledge graph of one of your own documents. The document stays searchable, "
        "and the graph can be built again."
    ),
    input_schema=_closed({"document_id": DOCUMENT_ID_SCHEMA}, ["document_id"]),
    output_schema=_closed(
        {"document_id": DOCUMENT_ID_SCHEMA, "deleted": {"type": "boolean", "enum": [True]}},
        ["document_id", "deleted"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
KNOWLEDGE_CAPABILITIES = (BUILD_KNOWLEDGE_GRAPH, QUERY_KNOWLEDGE_GRAPH, ANSWER_FROM_GRAPH,
                          EXPORT_KNOWLEDGE_GRAPH, DELETE_KNOWLEDGE_GRAPH)  # fmt: skip
KNOWLEDGE_RESULTS = (BUILD_RESULT, GRAPH_ANSWER_RESULT)
"""Shapes ``get_job_result`` may return for the two knowledge jobs."""
