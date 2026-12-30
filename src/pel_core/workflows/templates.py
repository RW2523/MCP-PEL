"""Workflow templates and their validator (P6.1).

A template is a reviewed TOML file: typed inputs, nodes that each call one registered capability
(or a built-in deterministic transform), explicit edges (``depends_on``), an optional fallback per
node, and named outputs. Templates are immutable: id and version name exactly one file, whose
SHA-256 is recorded in every run.

References: ``"$input.<name>"`` or ``"$node.<id>.<path>"`` as a whole argument value (typed), or
``{{input.<name>}}`` / ``{{node.<id>.<path>}}`` inside text. A path may use ``[*]`` for every item
of an array. A node may reference only inputs and nodes it depends on.

The validator refuses: duplicate or bad ids; unknown capabilities; tools
only a person may start; more than MAX_NODES nodes or
more than MAX_DEPTH levels; cycles; edges to unknown nodes; references to undeclared inputs or to
nodes that are not dependencies; whole-value references whose type (from the source capability's
output schema) does not fit the target's input schema; fallbacks that would see data their primary
did not; outputs that do not resolve; and outputs whose label could not be released.
"""

from __future__ import annotations

import hashlib
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from pel_core.schemas import CapabilityDefinition, Contract, SideEffectClass

MAX_NODES = 8
MAX_DEPTH = 4
LABEL_ORDER = ("L0", "L1", "L2", "L3", "L4")
RELEASABLE = "L2"
TRANSFORMS = {"format_text"}
PERSON_ONLY = frozenset({"execute_browser_task", "stop_computer_session"})
"""Only a person starts or stops an automation session (ADR-0048)."""
"""Built-in deterministic transforms: no model, no data access, no permission of their own."""
OUTPUT_LABELS = {
    "compute_privately": "L1",
    "compare_privately": "L1",  # a released yes/no about private data, as for agents (R14)
    "list_capabilities": "L0",
    "search_documents": "L2",  # only L0-L2 text is ever excerpted
    "extract_presentation": "L2",  # only decks labelled L0-L2 are read (ADR-0025)
    "read_news_feeds": "L0",  # public feeds (ADR-0027)
    "propose_meeting_times": "L2",  # the owner's own free times (ADR-0027)
}
"""Labels of capability outputs that do not depend on their inputs. Others inherit."""
_ID = r"^[a-z][a-z0-9_]{0,39}$"
_WHOLE = re.compile(r"^\$(input|node)\.([a-z][a-z0-9_]*)(?:\.(.+))?$")
_INLINE = re.compile(r"\{\{(input|node)\.([a-z][a-z0-9_]*)(?:\.([^}]+))?\}\}")


class TemplateError(ValueError):
    """A template that may not run. Carries a fixed reason code."""


class InputSpec(Contract):
    type: Literal["enum", "string"]
    values: tuple[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")], ...] = ()
    max_length: Annotated[int, Field(ge=1, le=2000)] = 200


class NodeSpec(Contract):
    id: Annotated[str, Field(pattern=_ID)]
    capability: Annotated[str, Field(pattern=_ID)]
    arguments: dict[str, Any] = Field(default_factory=dict)
    depends_on: tuple[Annotated[str, Field(pattern=_ID)], ...] = ()
    fallback: Annotated[str, Field(pattern=_ID)] | None = None
    requires_approval: bool = False
    """Run only with an operator's approval of this exact plan (P6.3)."""


class WorkflowTemplate(Contract):
    id: Annotated[str, Field(pattern=_ID)]
    version: Annotated[int, Field(ge=1, le=10_000)]
    description: Annotated[str, Field(max_length=300)]
    max_parallel: Annotated[int, Field(ge=1, le=4)] = 2
    inputs: dict[str, InputSpec]
    nodes: tuple[NodeSpec, ...]
    outputs: dict[str, str]
    standing_approval_days: Annotated[int, Field(ge=0, le=30)] = 0
    """E5b (ADR-0027): when above 0, one approval of this exact plan covers repeated runs (a
    schedule) for this many days, at most ``standing_approval_runs`` times."""
    standing_approval_runs: Annotated[int, Field(ge=1, le=500)] = 60
    digest: str = ""

    @property
    def key(self) -> str:
        return f"{self.id}_v{self.version}"

    def node(self, node_id: str) -> NodeSpec:
        return next(n for n in self.nodes if n.id == node_id)

    @property
    def gated(self) -> list[str]:
        """Nodes that need an approved plan."""
        return [n.id for n in self.nodes if n.requires_approval]

    @property
    def standby(self) -> set[str]:
        """Nodes that run only as a fallback."""
        return {n.fallback for n in self.nodes if n.fallback}


def references(value: Any) -> list[tuple[str, str, str | None, bool]]:
    """Every (kind, name, path, whole) reference inside an argument value."""
    found: list[tuple[str, str, str | None, bool]] = []
    if isinstance(value, str):
        whole = _WHOLE.fullmatch(value)
        if whole:
            found.append((whole.group(1), whole.group(2), whole.group(3), True))
        else:
            found.extend(
                (m.group(1), m.group(2), m.group(3), False) for m in _INLINE.finditer(value)
            )
    elif isinstance(value, Mapping):
        for item in value.values():
            found.extend(references(item))
    elif isinstance(value, list | tuple):
        for item in value:
            found.extend(references(item))
    return found


def schema_at(schema: Mapping[str, Any], path: str) -> Mapping[str, Any] | None:
    """The JSON Schema for ``path`` (dot-separated; ``name[*]`` for array items). A path through
    ``[*]`` yields the item schema marked ``_many``: it names several values, never one."""
    current: Mapping[str, Any] | None = schema
    many = False
    for part in path.split("."):
        if current is None:
            return None
        through_items = part.endswith("[*]")
        name = part[:-3] if through_items else part
        current = (current.get("properties") or {}).get(name)
        if current is not None and through_items:
            if current.get("type") != "array":
                return None
            current = current.get("items")
            many = True
    if current is None:
        return None
    return {**current, "_many": True} if many else current


def _types(schema: Mapping[str, Any]) -> set[str]:
    declared = schema.get("type")
    if declared is None:
        return {"string"} if "enum" in schema else set()
    return {declared} if isinstance(declared, str) else set(declared)


def _fits(source: Mapping[str, Any], target: Mapping[str, Any]) -> bool:
    source_types = _types(source) - {"null"}
    target_types = _types(target)
    if "number" in target_types:
        target_types = target_types | {"integer"}
    if source.get("_many"):
        return False  # an array of values never fills a scalar argument whole
    if not source_types or not source_types <= target_types:
        return False
    if "enum" in target:
        return "enum" in source and set(source["enum"]) <= set(target["enum"])
    return True


def _depth(template: WorkflowTemplate) -> int:
    nodes = {n.id: n for n in template.nodes}
    memo: dict[str, int] = {}
    visiting: set[str] = set()

    def depth(node_id: str) -> int:
        if node_id in memo:
            return memo[node_id]
        if node_id in visiting:
            raise TemplateError("cycle")
        visiting.add(node_id)
        node = nodes[node_id]
        value = 1 + max((depth(d) for d in node.depends_on), default=0)
        visiting.discard(node_id)
        memo[node_id] = value
        return value

    return max((depth(n) for n in nodes), default=0)


def output_schema_of(capability: CapabilityDefinition | None, name: str) -> Mapping[str, Any]:
    """Output schema of a node's capability; ``format_text`` yields ``{"result": {"text"}}``."""
    if name == "format_text" or capability is None:
        return {"type": "object", "properties": {"result": {"type": "object", "properties": {
            "text": {"type": "string"}}}}}  # fmt: skip
    return capability.output_schema


def static_label(template: WorkflowTemplate, node_id: str) -> str:
    node = template.node(node_id)
    own = OUTPUT_LABELS.get(node.capability)
    if own is not None:
        return own
    inherited = [static_label(template, d) for d in node.depends_on]
    return max(inherited, key=LABEL_ORDER.index, default="L0")


def validate_template(
    template: WorkflowTemplate, capabilities: Mapping[str, CapabilityDefinition]
) -> WorkflowTemplate:
    ids = [n.id for n in template.nodes]
    if not ids or len(ids) > MAX_NODES:
        raise TemplateError("node_count")
    if len(set(ids)) != len(ids):
        raise TemplateError("duplicate_node")
    known = set(ids)
    for node in template.nodes:
        if node.capability not in capabilities and node.capability not in TRANSFORMS:
            raise TemplateError("unknown_capability")
        if node.capability in PERSON_ONLY:
            raise TemplateError("person_only")
        definition = capabilities.get(node.capability)
        if (
            definition is not None
            and definition.side_effect is SideEffectClass.EXTERNAL_EFFECT
            and not node.requires_approval
        ):
            raise TemplateError("external_effect_needs_approval")  # E5b (ADR-0027)
        if not set(node.depends_on) <= known or node.id in node.depends_on:
            raise TemplateError("dangling_edge")
        for kind, name, path, _whole in references(node.arguments):
            if kind == "input" and name not in template.inputs:
                raise TemplateError("unknown_input")
            if kind == "node" and name not in node.depends_on:
                raise TemplateError("undeclared_dependency")
            if kind == "node" and path is None:
                raise TemplateError("reference_without_path")
            if kind == "node" and path is not None:
                source_cap = capabilities.get(template.node(name).capability)
                source = output_schema_of(source_cap, template.node(name).capability)
                if schema_at(source, path) is None:
                    raise TemplateError("unknown_output_path")
        _check_types(template, node, capabilities)
        if node.fallback is not None:
            if node.fallback not in known or node.fallback == node.id:
                raise TemplateError("dangling_fallback")
            fallback = template.node(node.fallback)
            if not set(fallback.depends_on) <= set(node.depends_on):
                raise TemplateError("fallback_sees_more")
            if fallback.fallback is not None:
                raise TemplateError("nested_fallback")
    if _depth(template) > MAX_DEPTH:
        raise TemplateError("too_deep")
    standby = template.standby
    for name, reference in template.outputs.items():
        match = _WHOLE.fullmatch(reference)
        if not re.fullmatch(_ID, name) or match is None or match.group(1) != "node":
            raise TemplateError("bad_output")
        node_id, path = match.group(2), match.group(3)
        if node_id not in known or node_id in standby or path is None:
            raise TemplateError("bad_output")
        node = template.node(node_id)
        for candidate in (node, *([template.node(node.fallback)] if node.fallback else [])):
            schema = output_schema_of(capabilities.get(candidate.capability), candidate.capability)
            if schema_at(schema, path) is None:
                raise TemplateError("unknown_output_path")
        if LABEL_ORDER.index(static_label(template, node_id)) > LABEL_ORDER.index(RELEASABLE):
            raise TemplateError("output_not_releasable")
    return template


def _check_types(
    template: WorkflowTemplate, node: NodeSpec, capabilities: Mapping[str, CapabilityDefinition]
) -> None:
    if node.capability in TRANSFORMS:
        if set(node.arguments) != {"text"} or not isinstance(node.arguments["text"], str):
            raise TemplateError("bad_transform")
        return
    capability = capabilities[node.capability]

    def walk(value: Any, target: Mapping[str, Any] | None) -> None:
        if target is None:
            raise TemplateError("unknown_argument")
        if isinstance(value, Mapping):
            for key, item in value.items():
                walk(item, (target.get("properties") or {}).get(key))
            return
        if isinstance(value, list):
            # Lists are checked like everything else (R15): the target must take an array no
            # longer than this one, and every item must fit the item schema.
            kinds = target.get("type")
            if "array" not in (kinds if isinstance(kinds, list) else [kinds]):
                raise TemplateError("type_mismatch")
            if len(value) > int(target.get("maxItems", len(value))):
                raise TemplateError("type_mismatch")
            for item in value:
                walk(item, target.get("items"))
            return
        if not isinstance(value, str):
            return
        whole = _WHOLE.fullmatch(value)
        if whole is None:
            return
        kind, name, path = whole.group(1), whole.group(2), whole.group(3)
        if kind == "input":
            spec = template.inputs[name]
            source: Mapping[str, Any] = (
                {"type": "string", "enum": list(spec.values)} if spec.type == "enum"
                else {"type": "string", "maxLength": spec.max_length}
            )  # fmt: skip
        else:
            dependency = template.node(name)
            source = (
                schema_at(
                    output_schema_of(
                        capabilities.get(dependency.capability), dependency.capability
                    ),
                    path or "",
                )
                or {}
            )
        if not _fits(source, target):
            raise TemplateError("type_mismatch")

    walk(node.arguments, capability.input_schema)


def load_templates(
    directory: Path,
    capabilities: Mapping[str, CapabilityDefinition],
    *,
    skip_unavailable: bool = False,
) -> dict[str, WorkflowTemplate]:
    """Load and validate every template. Any invalid file stops the load (fail closed). With
    ``skip_unavailable``, a valid template needing a capability this gateway does not offer is
    left out instead."""
    loaded: dict[str, WorkflowTemplate] = {}
    for path in sorted(directory.glob("*.toml")):
        data = path.read_bytes()
        try:
            raw = tomllib.loads(data.decode())
            template = WorkflowTemplate.model_validate(
                {**raw, "digest": hashlib.sha256(data).hexdigest()}, strict=False
            )
        except (ValueError, ValidationError):
            raise TemplateError(f"invalid_template:{path.name}") from None
        if path.stem != template.key:
            raise TemplateError(f"file_name_mismatch:{path.name}")
        if template.key in loaded:
            raise TemplateError(f"duplicate_template:{path.name}")
        needed = {n.capability for n in template.nodes} - TRANSFORMS
        if skip_unavailable and not needed <= set(capabilities):
            continue
        try:
            validate_template(template, capabilities)
        except TemplateError as error:
            raise TemplateError(f"{error}:{path.name}") from None
        loaded[template.key] = template
    return loaded
