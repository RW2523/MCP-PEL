"""Collections, summaries and comparisons of documents (ADR-0054, ADR-0056)."""

from __future__ import annotations

from typing import Any

from pel_core.registry.document_types import (
    COLLECTION_ID_SCHEMA,
    DOCUMENT_ID_SCHEMA,
    LABEL_SCHEMA,
    job_output,
)
from pel_core.registry.jobs import _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

NAME_SCHEMA: dict[str, Any] = {"type": "string", "minLength": 1, "maxLength": 80}
_IDS: dict[str, Any] = {
    "type": "array", "maxItems": 200, "uniqueItems": True, "items": DOCUMENT_ID_SCHEMA,
}  # fmt: skip
_WAIT = {"type": "integer", "minimum": 0, "maximum": 20}
_COUNT = {"type": "integer", "minimum": 0}
_ONE = _closed(
    {
        "collection_id": COLLECTION_ID_SCHEMA,
        "name": NAME_SCHEMA,
        "document_ids": _IDS,
        "unavailable": _COUNT,
        "updated_at": {"type": "string"},
    },
    ["collection_id", "name", "document_ids", "unavailable", "updated_at"],
)
_SUMMARY = frozenset({ReleaseFormat.SUMMARY})

CREATE_COLLECTION = CapabilityDefinition(
    name="create_collection",
    version="0.1.0",
    description=(
        "Group searchable documents you may see under a name of your own. The collection is "
        "yours alone and gives nobody access to anything."
    ),
    input_schema=_closed({"name": NAME_SCHEMA, "document_ids": _IDS}, ["name"]),
    output_schema=_ONE,
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=_SUMMARY,
)
UPDATE_COLLECTION = CapabilityDefinition(
    name="update_collection",
    version="0.1.0",
    description="Rename one of your collections, or add and remove documents.",
    input_schema=_closed(
        {
            "collection_id": COLLECTION_ID_SCHEMA,
            "name": NAME_SCHEMA,
            "add_document_ids": _IDS,
            "remove_document_ids": _IDS,
        },
        ["collection_id"],
    ),
    output_schema=_ONE,
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=_SUMMARY,
)
LIST_COLLECTIONS = CapabilityDefinition(
    name="list_collections",
    version="0.1.0",
    description=(
        "List your collections with the documents in them that you may see now. `unavailable` "
        "counts the ones that were deleted or are no longer shared with you."
    ),
    input_schema=_closed({}, []),
    output_schema=_closed(
        {"collections": {"type": "array", "maxItems": 50, "items": _ONE}}, ["collections"]
    ),
    side_effect=SideEffectClass.NONE,
    release_formats=_SUMMARY,
)
DELETE_COLLECTION = CapabilityDefinition(
    name="delete_collection",
    version="0.1.0",
    description="Delete one of your collections. Its documents stay.",
    input_schema=_closed({"collection_id": COLLECTION_ID_SCHEMA}, ["collection_id"]),
    output_schema=_closed(
        {"collection_id": COLLECTION_ID_SCHEMA, "deleted": {"type": "boolean", "enum": [True]}},
        ["collection_id", "deleted"],
    ),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    destructive=True,
    release_formats=_SUMMARY,
)

_CITATIONS = {"type": "array", "minItems": 1, "maxItems": 5, "items": {"type": "integer"}}
_SOURCES = {
    "type": "array",
    "maxItems": 200,
    "items": _closed(
        {
            "n": {"type": "integer"},
            "document_id": DOCUMENT_ID_SCHEMA,
            "chunk": {"type": "integer"},
            "excerpt": {"type": "string", "maxLength": 800},
        },
        ["n", "document_id", "chunk", "excerpt"],
    ),
}
_READ = {
    "document_id": DOCUMENT_ID_SCHEMA, "label": LABEL_SCHEMA, "passages_read": _COUNT,
    "passages_total": _COUNT,
}  # fmt: skip
SUMMARY_RESULT = _closed(
    {
        "documents": {
            "type": "array",
            "maxItems": 8,
            "items": _closed(
                {
                    **_READ,
                    "points": {
                        "type": "array",
                        "maxItems": 8,
                        "items": _closed(
                            {
                                "text": {"type": "string", "maxLength": 400},
                                "citations": _CITATIONS,
                            },
                            ["text", "citations"],
                        ),
                    },
                    "dropped": _COUNT,
                },
                [*_READ, "points", "dropped"],
            ),
        },
        "documents_left_out": _COUNT,
        "sources": _SOURCES,
    },
    ["documents", "documents_left_out", "sources"],
)
COMPARISON_RESULT = _closed(
    {
        "documents": {"type": "array", "maxItems": 4, "items": _closed(_READ, [*_READ])},
        "documents_left_out": _COUNT,
        "points": {
            "type": "array",
            "maxItems": 8,
            "items": _closed(
                {
                    "topic": {"type": "string", "maxLength": 120},
                    "relation": {"type": "string", "enum": ["same", "different", "one_only"]},
                    "statements": {
                        "type": "array",
                        "maxItems": 4,
                        "items": _closed(
                            {
                                "document_id": DOCUMENT_ID_SCHEMA,
                                "text": {"type": "string", "maxLength": 300},
                                "citations": _CITATIONS,
                            },
                            ["document_id", "text", "citations"],
                        ),
                    },
                },
                ["topic", "relation", "statements"],
            ),
        },
        "dropped": _COUNT,
        "sources": _SOURCES,
    },
    ["documents", "documents_left_out", "points", "dropped", "sources"],
)


def _which(most: int, least: int) -> dict[str, Any]:
    return {
        "document_ids": {**_IDS, "minItems": least, "maxItems": most},
        "collection_id": COLLECTION_ID_SCHEMA,
        "about": {"type": "string", "minLength": 1, "maxLength": 300},
        "wait_seconds": _WAIT,
    }


SUMMARIZE_DOCUMENTS = CapabilityDefinition(
    name="summarize_documents",
    version="0.1.0",
    description=(
        "Summarise documents you may see (up to 8, by id or as a collection), each in cited "
        "points. A point whose numbers, names or words are not in its cited passages is dropped "
        "and counted. Long documents are read in part, and the answer says how much."
    ),
    input_schema=_closed(_which(8, 1), []),
    output_schema=job_output(SUMMARY_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=_SUMMARY,
)
COMPARE_DOCUMENTS = CapabilityDefinition(
    name="compare_documents",
    version="0.1.0",
    description=(
        "Compare 2 to 4 documents you may see (by id or as a collection): where the passages read "
        "agree, differ or stand alone, each statement cited from its own document. Whether two "
        "statements agree is the local model's reading of them."
    ),
    input_schema=_closed(_which(4, 2), []),
    output_schema=job_output(COMPARISON_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=_SUMMARY,
)
COLLECTION_CAPABILITIES = (
    CREATE_COLLECTION, UPDATE_COLLECTION, LIST_COLLECTIONS, DELETE_COLLECTION,
    SUMMARIZE_DOCUMENTS, COMPARE_DOCUMENTS,
)  # fmt: skip
READING_RESULTS = (SUMMARY_RESULT, COMPARISON_RESULT)
"""Shapes ``get_job_result`` may return for the two jobs."""
