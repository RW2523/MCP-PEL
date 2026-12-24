"""Knowledge graph capabilities (W3, ADR-0037)."""

from __future__ import annotations

from typing import Any

from pel_core.knowledge import KINDS, MAX_ENTITIES, MAX_RELATIONS
from pel_core.registry.documents import DOCUMENT_ID_SCHEMA, _job_output
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

_NAME: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": 120}
_PREDICATE: dict[str, Any] = {"type": "string", "pattern": "^[a-z][a-z0-9]*( [a-z0-9]+){0,3}$",
                              "maxLength": 60}  # fmt: skip
_CHUNK: dict[str, Any] = {"type": "integer", "minimum": 0}
_WAIT = {"type": "integer", "minimum": 0, "maximum": 20}

BUILD_RESULT = _closed(
    {
        "document_id": DOCUMENT_ID_SCHEMA,
        "chunks_read": {"type": "integer", "minimum": 0},
        "chunks_total": {"type": "integer", "minimum": 0},
        "entities": {"type": "integer", "minimum": 0},
        "relations": {"type": "integer", "minimum": 0},
    },
    ["document_id", "chunks_read", "chunks_total", "entities", "relations"],
)
RELATION = _closed(
    {
        "subject": _NAME,
        "predicate": _PREDICATE,
        "object": _NAME,
        "document_id": DOCUMENT_ID_SCHEMA,
        "chunk": _CHUNK,
    },
    ["subject", "predicate", "object", "document_id", "chunk"],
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
    },
    ["answer", "grounded", "citations", "facts", "sources"],
)

BUILD_KNOWLEDGE_GRAPH = CapabilityDefinition(
    name="build_knowledge_graph",
    version="0.1.0",
    description=(
        "Build the knowledge graph of one of your indexed documents: a local model reads it "
        "chunk by chunk and keeps only facts whose names occur in the text. Replaces an earlier "
        "graph of that document. Then poll get_job_status and get_job_result."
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
    version="0.1.0",
    description=(
        "Look up the knowledge graphs of the documents you may see: an entity by name and the "
        "relations around it (depth 1 or 2), or the most-mentioned entities. Each relation "
        "names its document and chunk."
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
                    },
                    ["document_id", "entities", "relations", "chunks_read", "chunks_total"],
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
        },
        ["graphs", "entities", "relations"],
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
ANSWER_FROM_GRAPH = CapabilityDefinition(
    name="answer_from_graph",
    version="0.1.0",
    description=(
        "Answer a question from the knowledge graphs and documents you may see (GraphRAG), "
        "citing numbered facts and excerpts. The answer is withheld if a citation or a number "
        "cannot be traced to what it cites."
    ),
    input_schema=_closed(
        {"question": {"type": "string", "minLength": 1, "maxLength": 500}, "wait_seconds": _WAIT},
        ["question"],
    ),
    output_schema=_job_output(GRAPH_ANSWER_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)
KNOWLEDGE_CAPABILITIES = (BUILD_KNOWLEDGE_GRAPH, QUERY_KNOWLEDGE_GRAPH, ANSWER_FROM_GRAPH)
KNOWLEDGE_RESULTS = (BUILD_RESULT, GRAPH_ANSWER_RESULT)
"""Shapes ``get_job_result`` may return for the two knowledge jobs."""
