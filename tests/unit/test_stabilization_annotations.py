"""MCP tool annotations tell hosts the truth (stabilization R07).

Before the fix every tool said ``destructiveHint: false`` (deletes and cancels included) and
write tools were not distinguished from reads beyond ``readOnlyHint``. Hosts use these hints to
decide when to ask the person first.
"""

from __future__ import annotations

import pytest

from pel_core.catalog import all_groups
from pel_core.gateway.mcp_server import _to_tool
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

# Every tool the code can offer, as the gateway marks it (final stabilization: before, a hand-made
# list of 32 left out the workflow, agent, coder and forecast tools).
ALL = tuple(d for _, _, definitions in all_groups()[0] for d in definitions)
DESTRUCTIVE = {"delete_artifact", "delete_document", "delete_collection",
               "delete_knowledge_graph", "cancel_job", "stop_vision_session",
               "stop_voice_session",
               "stop_computer_session", "cancel_schedule"}  # fmt: skip
OPEN_WORLD = {
    "read_news_feeds",
    "send_agent_notification",
    "propose_meeting_times",
    "run_workflow",
    "schedule_task",
}  # the last two: a template can notify the owner


@pytest.mark.parametrize("definition", ALL, ids=lambda d: d.name)
def test_annotations_match_what_the_tool_does(definition: CapabilityDefinition) -> None:
    hints = _to_tool(definition).annotations
    assert hints is not None
    reads = definition.side_effect is SideEffectClass.NONE
    assert hints.read_only_hint is reads
    assert hints.destructive_hint is (definition.name in DESTRUCTIVE)
    assert hints.idempotent_hint is (reads or definition.name in DESTRUCTIVE)
    assert hints.open_world_hint is (definition.name in OPEN_WORLD)  # final stabilization


def test_every_delete_or_cancel_is_marked_destructive() -> None:
    for definition in ALL:
        if definition.name.startswith(("delete_", "cancel_", "remove_", "revoke_")):
            assert definition.destructive, definition.name


def test_a_read_cannot_be_declared_destructive() -> None:
    with pytest.raises(ValueError, match="read-only capability cannot be destructive"):
        CapabilityDefinition(
            name="list_things", version="0.1.0", description="x",
            input_schema={"type": "object", "additionalProperties": False, "properties": {}},
            output_schema={"type": "object", "additionalProperties": False, "properties": {}},
            side_effect=SideEffectClass.NONE, release_formats=frozenset({ReleaseFormat.SUMMARY}),
            destructive=True,
        )  # fmt: skip


def test_every_tool_is_covered() -> None:
    assert len({d.name for d in ALL}) == len(ALL) == 81
    # TOOL_REFERENCE.md (F2 +4, W3 +6, W4 +2, ADR-0046 +1, ADR-0047 +1, A1 speech +4,
    # ADR-0051 +2, ADR-0052 +2, collections, summaries and comparisons +6, graph deletion +1)
