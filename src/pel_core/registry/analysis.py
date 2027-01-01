"""``analyze_document`` and ``generate_embeddings`` (F1, ADR-0033)."""

from __future__ import annotations

from typing import Any

from pel_core.jobs.analysis import MAX_TEXT_CHARS
from pel_core.models import EMBEDDING_MODEL
from pel_core.registry.jobs import JOB_ID_SCHEMA, STATE_SCHEMA, WAITING_SCHEMA, _closed
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass
from pel_core.vector.qdrant import DIMENSIONS

MAX_EMBED_TEXTS = 16
MAX_EMBED_CHARS = 2000
EMBEDDING_DIMENSIONS = DIMENSIONS  # nomic-embed-text, as the vector store expects

ANALYSIS_RESULT = _closed(
    {
        "artifact_id": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
        "format": {"type": "string", "enum": ["text", "pdf", "docx", "xlsx", "pptx", "scan"]},
        "unit_kind": {"type": "string", "enum": ["pages", "sections", "sheets", "slides"]},
        "units": {"type": "integer", "minimum": 0},
        "words": {"type": "integer", "minimum": 0},
        "tables": {"type": "integer", "minimum": 0},
        "headings": {"type": "array", "maxItems": 20,
                     "items": {"type": "string", "maxLength": 120}},
        "text": {"type": ["string", "null"], "maxLength": MAX_TEXT_CHARS},
        "truncated": {"type": "boolean"},
        "model_read": {"type": "boolean"},
        "model_read_pages": {"type": "integer", "minimum": 0},
        "unread_pages": {"type": "integer", "minimum": 0},
        "label": {"type": "string", "enum": ["L0", "L1", "L2", "L3", "L4"]},
    },
    ["artifact_id", "format", "unit_kind", "units", "words", "tables", "headings", "text",
     "truncated", "model_read", "model_read_pages", "unread_pages", "label"],
)  # fmt: skip

EMBEDDINGS_RESULT = _closed(
    {
        "model": {"type": "string", "enum": [EMBEDDING_MODEL]},
        "dimensions": {"type": "integer", "enum": [EMBEDDING_DIMENSIONS]},
        "vectors": {
            "type": "array",
            "maxItems": MAX_EMBED_TEXTS,
            "items": {"type": "array", "minItems": EMBEDDING_DIMENSIONS,
                      "maxItems": EMBEDDING_DIMENSIONS, "items": {"type": "number"}},
        },
    },
    ["model", "dimensions", "vectors"],
)  # fmt: skip


def _job_output(result: dict[str, Any]) -> dict[str, Any]:
    return _closed(
        {
            "job_id": JOB_ID_SCHEMA,
            "state": STATE_SCHEMA,
            "attempts": {"type": "integer"},
            "waiting_for": WAITING_SCHEMA,
            "error_code": {"type": "string", "pattern": "^[a-z][a-z0-9_]{0,47}$"},
            "result": result,
        },
        ["job_id", "state", "attempts"],
    )


ANALYZE_DOCUMENT = CapabilityDefinition(
    name="analyze_document",
    version="0.3.0",
    description=(
        "Read one of your stored text, PDF, Word, Excel or PowerPoint files, or a PNG or JPEG "
        "scan: its structure, and its text for labels up to L2. The local vision model reads scans "
        "and up to 10 PDF pages without text, and may misread; unread_pages counts pages left out."
    ),
    input_schema=_closed(
        {
            "artifact_id": {"type": "string", "pattern": "^art-[0-9a-f]{32}$"},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
        },
        ["artifact_id"],
    ),
    output_schema=_job_output(ANALYSIS_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

GENERATE_EMBEDDINGS = CapabilityDefinition(
    name="generate_embeddings",
    version="0.1.0",
    description=(
        "Embed up to 16 short texts you send with the local embedding model and get the vectors "
        "back. Only your own text: vectors of anything stored on the server never leave."
    ),
    input_schema=_closed(
        {
            "texts": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_EMBED_TEXTS,
                "items": {"type": "string", "minLength": 1, "maxLength": MAX_EMBED_CHARS},
            },
            "purpose": {"type": "string", "enum": ["document", "query"]},
            "wait_seconds": {"type": "integer", "minimum": 0, "maximum": 20},
        },
        ["texts"],
    ),
    output_schema=_job_output(EMBEDDINGS_RESULT),
    side_effect=SideEffectClass.PRIVATE_WRITE,
    release_formats=frozenset({ReleaseFormat.SUMMARY}),
)

ANALYSIS_CAPABILITIES = (ANALYZE_DOCUMENT,)
EMBEDDING_CAPABILITIES = (GENERATE_EMBEDDINGS,)
