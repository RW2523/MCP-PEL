"""Schemas that the document, collection and knowledge tools share."""

from __future__ import annotations

from typing import Any

from pel_core.registry.jobs import JOB_ID_SCHEMA, STATE_SCHEMA, WAITING_SCHEMA, _closed

DOCUMENT_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": "^doc-[0-9a-f]{32}$"}
COLLECTION_ID_SCHEMA: dict[str, Any] = {"type": "string", "pattern": "^col-[0-9a-f]{32}$"}
LABEL_SCHEMA: dict[str, Any] = {"type": "string", "enum": ["L0", "L1", "L2", "L3", "L4"]}


def job_output(result: dict[str, Any]) -> dict[str, Any]:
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
