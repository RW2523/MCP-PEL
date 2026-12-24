"""F1 lineage edges (ADR-0033): MCP-PEL's own handles only, inputs before outputs, bounded."""

from __future__ import annotations

from pel_core.lineage import MAX_EDGES, edges

ART = "art-" + "1" * 32
DOC = "doc-" + "2" * 32
RCPT = "rcpt-" + "3" * 32


def test_inputs_come_from_the_request_and_outputs_from_the_result() -> None:
    request = {"artifact_id": ART, "inputs": {"topic": "hotel"}}
    result = {"document_id": DOC, "lineage": [{"receipt_id": RCPT, "artifact": ART}]}
    found = edges(request, result)
    assert found == [("input", ART), ("output", DOC), ("output", RCPT)]


def test_only_well_formed_handles_count() -> None:
    noise = {"text": f"see {ART}", "id": "art-xyz", "other": "job-" + "4" * 32, "n": 5}
    assert edges(noise, {"value": "rcpt-short"}) == []


def test_edges_are_bounded_and_deep_values_ignored() -> None:
    many = {"ids": [f"art-{i:032x}" for i in range(200)]}
    assert len(edges(many, {})) == MAX_EDGES
    deep: dict[str, object] = {"artifact_id": ART}
    for _ in range(12):
        deep = {"next": deep}
    assert edges(deep, {}) == []
