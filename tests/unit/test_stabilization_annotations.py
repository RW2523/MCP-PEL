"""MCP tool annotations tell hosts the truth (stabilization R07).

Before the fix every tool said ``destructiveHint: false`` (deletes and cancels included) and
write tools were not distinguished from reads beyond ``readOnlyHint``. Hosts use these hints to
decide when to ask the person first.
"""

from __future__ import annotations

import pytest

from pel_core.gateway.mcp_server import _to_tool
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.documents import DOCUMENT_CAPABILITIES
from pel_core.registry.egress_tools import (
    PROPOSE_MEETING_TIMES,
    SEND_AGENT_NOTIFICATION,
    news_capability,
)
from pel_core.registry.jobs import (
    IMAGE_GENERATION_CAPABILITIES,
    INFERENCE_CAPABILITIES,
    JOB_CAPABILITIES,
    PLANNER_CAPABILITIES,
    VISION_CAPABILITIES,
)
from pel_core.registry.live_vision import LIVE_VISION_CAPABILITIES
from pel_core.registry.presentations import EXTRACT_PRESENTATION
from pel_core.registry.schedules import schedule_capabilities
from pel_core.schemas import CapabilityDefinition, ReleaseFormat, SideEffectClass

ALL = (
    *BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES, *ARTIFACT_CAPABILITIES, *DOCUMENT_CAPABILITIES,
    *JOB_CAPABILITIES, *INFERENCE_CAPABILITIES, *VISION_CAPABILITIES, *PLANNER_CAPABILITIES,
    *IMAGE_GENERATION_CAPABILITIES, *LIVE_VISION_CAPABILITIES, EXTRACT_PRESENTATION,
    news_capability(["feed_a"]), SEND_AGENT_NOTIFICATION, PROPOSE_MEETING_TIMES,
    *schedule_capabilities({"ask": {"type": "object", "additionalProperties": False,
                                    "properties": {"question": {"type": "string"}}}}),
)  # fmt: skip
DESTRUCTIVE = {"delete_artifact", "delete_document", "cancel_job", "stop_vision_session",
               "cancel_schedule"}  # fmt: skip
OPEN_WORLD = {"read_news_feeds", "send_agent_notification", "propose_meeting_times"}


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
