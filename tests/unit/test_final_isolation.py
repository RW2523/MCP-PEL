"""Final isolation sweep, unit tier: no tool may take who the caller is from its arguments, every
tool's input is closed, and running jobs are re-authorized at least every five seconds.

Identity comes only from the verified token and the registry (ADR-0004). A tool argument named
``user_id``, ``tenant``, ``roles`` or the like would invite a caller (or the model behind an MCP
host) to claim authority, so none may exist at any depth of any input schema the gateway can
register; and an open object (``additionalProperties`` not false) would let one through unseen.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib
import pkgutil
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import pel_core.registry as registry_package
from pel_core.agents.profiles import load_profiles
from pel_core.egress import load_destinations
from pel_core.gateway.app import FORECAST_TOOLS
from pel_core.jobs.worker import Worker
from pel_core.registry.access import access_capabilities
from pel_core.registry.agents import agent_capabilities, apply_code_change_capability
from pel_core.registry.analysis import ANALYSIS_CAPABILITIES, EMBEDDING_CAPABILITIES
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES
from pel_core.registry.automation import AUTOMATION_CAPABILITIES
from pel_core.registry.backends import BACKEND_CAPABILITIES, SUITE_CAPABILITIES
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES
from pel_core.registry.collections import COLLECTION_CAPABILITIES
from pel_core.registry.documents import DOCUMENT_CAPABILITIES
from pel_core.registry.egress_tools import (
    PROPOSE_MEETING_TIMES,
    SEND_AGENT_NOTIFICATION,
    news_capability,
)
from pel_core.registry.forecast import estimate_capability
from pel_core.registry.jobs import (
    IMAGE_GENERATION_CAPABILITIES,
    INFERENCE_CAPABILITIES,
    JOB_CAPABILITIES,
    PLANNER_CAPABILITIES,
    VISION_CAPABILITIES,
)
from pel_core.registry.knowledge import KNOWLEDGE_CAPABILITIES
from pel_core.registry.live_vision import LIVE_VISION_CAPABILITIES
from pel_core.registry.presentations import EXTRACT_PRESENTATION
from pel_core.registry.preview import PREVIEW_EXECUTION
from pel_core.registry.private_api import private_api_capabilities
from pel_core.registry.recorded_video import RECORDED_VIDEO_CAPABILITIES
from pel_core.registry.schedules import schedule_capabilities
from pel_core.registry.self_service import SELF_SERVICE_CAPABILITIES
from pel_core.registry.speech import SPEECH_CAPABILITIES
from pel_core.registry.video import VIDEO_CAPABILITIES
from pel_core.registry.workflows import workflow_capabilities
from pel_core.schemas import CapabilityDefinition
from pel_core.vision.live import RECHECK_SECONDS
from pel_core.workflows import load_templates

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src" / "pel_core"

IDENTITY_NAMES = frozenset({
    "user", "user_id", "username", "tenant", "tenant_id", "role", "roles", "agent", "agent_id",
    "client", "client_id", "device", "device_id", "device_enrolled", "subject", "sub", "issuer",
    "iss", "sponsor", "sponsor_id", "sponsor_user_id", "sponsor_roles", "delegation_parent",
    "owner", "owner_id", "principal", "grant", "grant_id", "recipient_profile", "policy_version",
    "audience", "aud", "scope", "scopes", "token", "access_token", "authorization", "approved_by",
    "approval_id", "approver", "decided_by", "operator", "on_behalf_of", "impersonate",
})  # fmt: skip
"""Exact property names that would carry identity, authority or an approval."""
IDENTITY_PATTERN = re.compile(r"(^|_)(user|tenant|agent|client|device|grant|sponsor|owner)_id$")
REVIEWED = {
    # (tool, property): why it is not identity.
    ("index_document", "share_with_roles"): "who may read a document the caller owns: only "
    "roles the caller holds (document_tools checks), and readers are authorized on their own",
    ("run_workflow", "audience"): "review_presentation_v1's input: who the deck is for (free "
    "text in a prompt), not a token audience",
    ("schedule_task", "audience"): "the same workflow input, inside a scheduled run_workflow",
    ("validate_workflow", "audience"): "the same workflow input, checked without running (F1)",
}  # fmt: skip


def _base_definitions() -> tuple[CapabilityDefinition, ...]:
    feeds = sorted(
        d.id for d in load_destinations(ROOT / "egress" / "destinations_v1.toml").values()
        if d.kind == "feed"
    )  # fmt: skip
    return (
        *BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES, *JOB_CAPABILITIES, *ARTIFACT_CAPABILITIES,
        *INFERENCE_CAPABILITIES, *VISION_CAPABILITIES, *PLANNER_CAPABILITIES,
        *IMAGE_GENERATION_CAPABILITIES, *DOCUMENT_CAPABILITIES, *KNOWLEDGE_CAPABILITIES,
        *VIDEO_CAPABILITIES, *COLLECTION_CAPABILITIES,
        *LIVE_VISION_CAPABILITIES,
        *AUTOMATION_CAPABILITIES, *SPEECH_CAPABILITIES,
        *RECORDED_VIDEO_CAPABILITIES, *private_api_capabilities({}),
        apply_code_change_capability(), EXTRACT_PRESENTATION, news_capability(feeds),
        SEND_AGENT_NOTIFICATION, PROPOSE_MEETING_TIMES, *SELF_SERVICE_CAPABILITIES,
        PREVIEW_EXECUTION, *access_capabilities(["financial_reporting", "hr_case"]),
        *ANALYSIS_CAPABILITIES, *EMBEDDING_CAPABILITIES,
        *BACKEND_CAPABILITIES, *SUITE_CAPABILITIES,  # F2 (ADR-0034)
    )  # fmt: skip


def every_definition() -> tuple[CapabilityDefinition, ...]:
    """Every tool the gateway can register, built the way it builds them: the fixed definitions,
    the workflow and agent tools from the reviewed templates and profiles, the resource estimate
    and the schedule tools over all of them."""
    base = _base_definitions()
    by_name = {c.name: c for c in base}
    templates = load_templates(ROOT / "workflows", by_name, skip_unavailable=True)
    profiles = load_profiles(ROOT / "agents", frozenset(by_name), skip_unavailable=True)
    dynamic = (*workflow_capabilities(templates), *agent_capabilities(profiles))
    offered = {c.name for c in (*base, *dynamic)}
    schemas = {c.name: c.input_schema for c in (*base, *dynamic)}
    return (
        *base,
        *dynamic,
        estimate_capability(sorted(offered & FORECAST_TOOLS)),
        *schedule_capabilities(schemas),
    )


DEFINITIONS = every_definition()


def _property_names(schema: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Every (path, property name) declared anywhere in ``schema``."""
    if isinstance(schema, dict):
        for name in schema.get("properties", {}) or {}:
            yield path, name
        for key in ("patternProperties", "dependentSchemas"):
            for name in schema.get(key, {}) or {}:
                yield path, name
        for key, value in schema.items():
            yield from _property_names(value, f"{path}/{key}")
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            yield from _property_names(value, f"{path}[{index}]")


def _open_objects(schema: Any, path: str = "") -> Iterator[str]:
    """Paths of object schemas that accept properties they do not declare."""
    if isinstance(schema, dict):
        kind = schema.get("type")
        is_object = kind == "object" or (isinstance(kind, list) and "object" in kind)
        if (is_object or "properties" in schema) and schema.get(
            "additionalProperties"
        ) is not False:
            yield path or "/"
        if schema.get("patternProperties"):
            yield f"{path}/patternProperties"
        for key, value in schema.items():
            yield from _open_objects(value, f"{path}/{key}")
    elif isinstance(schema, list):
        for index, value in enumerate(schema):
            yield from _open_objects(value, f"{path}[{index}]")


def test_the_sweep_covers_every_definition_in_the_registry_package() -> None:
    """A new tool in any registry module must be in the sweep, or this fails."""
    swept = {c.name for c in DEFINITIONS}
    missing: list[str] = []
    for info in pkgutil.iter_modules(registry_package.__path__):
        module = importlib.import_module(f"{registry_package.__name__}.{info.name}")
        for attribute, value in vars(module).items():
            found = (
                [value] if isinstance(value, CapabilityDefinition)
                else [v for v in value if isinstance(v, CapabilityDefinition)]
                if isinstance(value, tuple | list) else []
            )  # fmt: skip
            missing += [f"{info.name}.{attribute}:{c.name}" for c in found if c.name not in swept]
    assert missing == []
    assert len(swept) == len(DEFINITIONS)  # one definition per name
    # The dynamic tools are really in the sweep (templates and profiles loaded).
    assert {"run_workflow", "run_agent", "schedule_task", "estimate_job_resources"} <= swept


@pytest.mark.parametrize("definition", DEFINITIONS, ids=lambda d: d.name)
def test_no_tool_takes_identity_from_its_arguments(definition: CapabilityDefinition) -> None:
    claimed = [
        f"{path or '/'}:{name}"
        for path, name in _property_names(definition.input_schema)
        if (name.lower() in IDENTITY_NAMES or IDENTITY_PATTERN.search(name.lower()))
        and (definition.name, name) not in REVIEWED
    ]
    assert claimed == [], f"{definition.name} declares identity-like inputs"


@pytest.mark.parametrize("definition", DEFINITIONS, ids=lambda d: d.name)
def test_every_input_schema_is_closed_at_every_depth(definition: CapabilityDefinition) -> None:
    schema = definition.input_schema
    assert schema.get("type") == "object"
    assert schema.get("additionalProperties") is False
    assert list(_open_objects(schema)) == [], definition.name


def test_the_reviewed_exceptions_are_still_needed() -> None:
    """An exception that no longer matches a real property is removed, not kept forever."""
    declared = {(c.name, name) for c in DEFINITIONS for _, name in _property_names(c.input_schema)}
    assert set(REVIEWED) <= declared


def test_the_sweep_would_catch_an_identity_argument() -> None:
    hostile = {
        "type": "object", "additionalProperties": False,
        "properties": {"request": {"type": "object", "additionalProperties": False,
                                   "properties": {"on_behalf": {"type": "object",
                                                                "additionalProperties": True,
                                                                "properties": {"tenant_id": {}}}}}},
    }  # fmt: skip
    names = [name for _, name in _property_names(hostile)]
    assert "tenant_id" in names
    assert list(_open_objects(hostile)) == ["/properties/request/properties/on_behalf"]


# --- re-authorization of running work --------------------------------------------------------


def test_running_jobs_are_reauthorized_at_least_every_five_seconds() -> None:
    (field,) = [f for f in dataclasses.fields(Worker) if f.name == "reauthorize_every"]
    assert isinstance(field.default, int | float)
    assert 0 < field.default <= 5.0
    assert 0 < RECHECK_SECONDS <= 5.0  # live vision sessions (ADR-0024)


def test_production_code_never_slows_the_reauthorization() -> None:
    """No product code passes or sets a slower interval than the default."""
    found: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            values: list[ast.expr] = []
            if isinstance(node, ast.keyword) and node.arg == "reauthorize_every":
                values.append(node.value)
            elif isinstance(node, ast.Assign | ast.AnnAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    named = isinstance(target, ast.Attribute) and target.attr == "reauthorize_every"
                    if named and node.value is not None:
                        values.append(node.value)
            for value in values:
                where = f"{path.relative_to(ROOT)}:{getattr(value, 'lineno', '?')}"
                if not isinstance(value, ast.Constant) or not isinstance(value.value, int | float):
                    found.append(f"{where} (not a literal)")
                elif not 0 < value.value <= 5.0:
                    found.append(f"{where} ({value.value})")
    assert found == []
