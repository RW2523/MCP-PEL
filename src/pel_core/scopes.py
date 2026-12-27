"""Application scopes (ADR-0045): which tool-group scope an application needs for a tool.

The owner allows each application a set of ``<group>:read`` and ``<group>:write`` scopes
(``pel.application_scopes``); the group names come from ``pel_core.catalog.SCOPE_GROUPS``. The
gateway refuses any tool whose scope the application is not allowed, at discovery and at every
call, so an application never reaches more than both the person and the application may.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from pel_core.schemas import CapabilityDefinition, SideEffectClass, TrustedContext

SCOPE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,47}:(read|write)$")
"""The same rule as the database check on ``pel.application_scopes.scope``."""
API_SCOPE_GROUPS = ("conversations",)
"""Scopes for application API resources that are not gateway tools (AP3): the person's own
conversations, messages and projects. Sending a message still needs the scope of the tool it
runs (``planner`` or ``local_inference``) and reading its answer ``jobs:read``."""


def required_scope(definition: CapabilityDefinition, group: str) -> str:
    """The scope an application needs for one tool: read for tools without side effects."""
    return f"{group}:{'read' if definition.side_effect is SideEffectClass.NONE else 'write'}"


def within_client_scopes(
    ctx: TrustedContext, definition: CapabilityDefinition, groups: Mapping[str, str]
) -> bool:
    """True for every client that is not an application; for an application, only when its
    allowed scopes cover this tool's group. A tool in no group is outside every scope."""
    if ctx.client_scopes is None:
        return True
    group = groups.get(definition.name)
    return group is not None and required_scope(definition, group) in ctx.client_scopes
