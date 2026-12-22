"""Generate docs/TOOL_REFERENCE.md from the capability definitions, policies and templates.

Every MCP tool the gateway can offer, as the code defines it: what it does, what it returns,
whether it writes or deletes, which setting switches it on, which policy documents permit it,
and its input and output fields. Generated, so it cannot drift from the code:

    uv run python tools/tool_reference.py           # write docs/TOOL_REFERENCE.md
    uv run python tools/tool_reference.py --check   # exit 1 if the file differs
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from pel_core.agents.profiles import load_profiles  # noqa: E402
from pel_core.egress import load_destinations  # noqa: E402
from pel_core.gateway.app import FORECAST_TOOLS  # noqa: E402
from pel_core.gateway.mcp_server import _to_tool  # noqa: E402
from pel_core.policy import load_policy_set  # noqa: E402
from pel_core.registry.agents import (  # noqa: E402
    agent_capabilities,
    apply_code_change_capability,
)
from pel_core.registry.artifacts import ARTIFACT_CAPABILITIES  # noqa: E402
from pel_core.registry.builtin import BUILTIN_CAPABILITIES, PREDICATE_CAPABILITIES  # noqa: E402
from pel_core.registry.documents import DOCUMENT_CAPABILITIES  # noqa: E402
from pel_core.registry.egress_tools import (  # noqa: E402
    PROPOSE_MEETING_TIMES,
    SEND_AGENT_NOTIFICATION,
    news_capability,
)
from pel_core.registry.forecast import estimate_capability  # noqa: E402
from pel_core.registry.jobs import (  # noqa: E402
    IMAGE_GENERATION_CAPABILITIES,
    INFERENCE_CAPABILITIES,
    JOB_CAPABILITIES,
    PLANNER_CAPABILITIES,
    VISION_CAPABILITIES,
)
from pel_core.registry.live_vision import LIVE_VISION_CAPABILITIES  # noqa: E402
from pel_core.registry.presentations import EXTRACT_PRESENTATION  # noqa: E402
from pel_core.registry.schedules import schedule_capabilities  # noqa: E402
from pel_core.registry.workflows import workflow_capabilities  # noqa: E402
from pel_core.schemas import CapabilityDefinition, SideEffectClass  # noqa: E402
from pel_core.workflows import load_templates  # noqa: E402

TARGET = ROOT / "docs" / "TOOL_REFERENCE.md"
ALWAYS = "always (real mode)"
GROUPS: list[tuple[str, str, tuple[CapabilityDefinition, ...]]] = [
    ("Private data", "always; `list_capabilities` and `compute_privately` also in test mode",
     (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES)),
    ("Jobs", ALWAYS, JOB_CAPABILITIES),
    ("Private files", ALWAYS, ARTIFACT_CAPABILITIES),
    ("Local inference (Ollama)", "`PEL_ENABLE_LOCAL_INFERENCE`",
     (*INFERENCE_CAPABILITIES, *VISION_CAPABILITIES)),
    ("Planner (Qwen4 on vLLM)", "`PEL_ENABLE_LOCAL_INFERENCE`", PLANNER_CAPABILITIES),
    ("Image generation (ComfyUI)",
     "`PEL_ENABLE_LOCAL_INFERENCE` and `PEL_ENABLE_IMAGE_GENERATION`",
     IMAGE_GENERATION_CAPABILITIES),
    ("Document search (Qdrant)", "`PEL_ENABLE_LOCAL_INFERENCE` and `PEL_ENABLE_DOCUMENTS`",
     DOCUMENT_CAPABILITIES),
    ("Live vision",
     "`PEL_ENABLE_LOCAL_INFERENCE`, `PEL_ENABLE_VIEWER` and `PEL_ENABLE_LIVE_VISION`",
     LIVE_VISION_CAPABILITIES),
    ("Coder changes", "agents on, a coder profile and a repository registry (ADR-0023)",
     (apply_code_change_capability(),)),
    ("Presentations", "always (real mode), with the confined sandbox (ADR-0025)",
     (EXTRACT_PRESENTATION,)),
    ("Egress: news, notifications, calendar",
     "`PEL_ENABLE_EGRESS`; the chat and calendar from the owner egress file (ADR-0027)",
     (news_capability(sorted(d.id for d in load_destinations(
         ROOT / "egress" / "destinations_v1.toml").values() if d.kind == "feed")),
      SEND_AGENT_NOTIFICATION, PROPOSE_MEETING_TIMES)),
]  # fmt: skip


def _templates_and_profiles() -> tuple[Any, Any]:
    capabilities = {c.name: c for group in GROUPS for c in group[2]}
    templates = load_templates(ROOT / "workflows", capabilities, skip_unavailable=True)
    profiles = load_profiles(ROOT / "agents", frozenset(capabilities), skip_unavailable=True)
    return templates, profiles


def _fields(schema: dict[str, Any]) -> str:
    properties = schema.get("properties", {})
    required = set(schema.get("required", []))
    if not properties:
        return "none"
    parts = []
    for name, spec in properties.items():
        kind = spec.get("type", "object" if "oneOf" in spec else "value")
        kind = "/".join(kind) if isinstance(kind, list) else kind
        if "enum" in spec:
            values = [v for v in spec["enum"] if v is not None]
            shown = ", ".join(str(v) for v in values[:6]) + (", …" if len(values) > 6 else "")
            kind = f"one of {shown}"
        parts.append(f"`{name}`{'' if name in required else '?'} ({kind})")
    return "; ".join(parts)


def _permits(name: str, documents: Any) -> str:
    found = sorted(
        f"{d.id} ({', '.join(sorted(c.value for c in d.checks))})"
        for d in documents
        if d.effect == "permit" and name in d.capabilities
    )
    return "; ".join(found) or "none (not offered to anyone)"


def render() -> str:
    documents = load_policy_set(ROOT / "policies").documents
    templates, profiles = _templates_and_profiles()
    groups = [
        *GROUPS,
        ("Workflows", "templates in `workflows/` that need only enabled tools",
         workflow_capabilities(templates)),
        ("Agents", "`PEL_ENABLE_AGENTS`, the planner, and profiles in `agents/`",
         agent_capabilities(profiles)),
        ("Resource estimates", "whenever a job tool is offered (ADR-0026)",
         (estimate_capability(sorted({c.name for g in GROUPS for c in g[2]} & FORECAST_TOOLS)),)),
        ("Schedules", "whenever a schedulable tool is offered (ADR-0025)",
         schedule_capabilities({c.name: c.input_schema for g in GROUPS for c in g[2]}
                               | {c.name: c.input_schema
                                  for c in (*workflow_capabilities(templates),
                                            *agent_capabilities(profiles))})),
    ]  # fmt: skip
    lines = [
        "# MCP tool reference",
        "",
        "Generated by `tools/tool_reference.py` from the capability definitions, the policy files,",
        "the workflow templates and the agent profiles; `--check` fails if this file drifts.",
        "Do not edit by hand.",
        "",
        "Every tool is typed (closed input and output schemas), authorized on every call, and",
        "returns only its declared fields: the gateway withholds any result that does not match",
        "the output schema. A tool that writes needs a write permit as well as an execution permit",
        "(ADR-0019). Errors are a fixed `code` and `message`, never details.",
        "",
        "Hints are the MCP annotations hosts see: read-only, destructive, idempotent. No tool",
        "reaches outside the Spark (`openWorldHint` is false for all).",
        "",
    ]
    for title, enabled_by, definitions in groups:
        lines += [f"## {title}", "", f"Enabled by: {enabled_by}.", ""]
        for definition in definitions:
            hints = _to_tool(definition).annotations
            assert hints is not None  # noqa: S101 - every tool carries annotations
            kind = (
                "read-only" if definition.side_effect is SideEffectClass.NONE
                else "write, destructive" if definition.destructive else "write"
            )  # fmt: skip
            lines += [
                f"### `{definition.name}` ({definition.version})",
                "",
                definition.description,
                "",
                f"- Kind: {kind}. Hints: readOnly={hints.read_only_hint}, "
                f"destructive={hints.destructive_hint}, idempotent={hints.idempotent_hint}.",
                "- Release formats: "
                + ", ".join(sorted(f.value for f in definition.release_formats))
                + ".",
                f"- Permitted by: {_permits(definition.name, documents)}.",
                f"- Input: {_fields(dict(definition.input_schema))}.",
                f"- Output: {_fields(dict(definition.output_schema))}.",
                "",
            ]
    return "\n".join(lines).rstrip() + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.is_file() else ""
        if current != text:
            print("docs/TOOL_REFERENCE.md is out of date: run tools/tool_reference.py")
            return 1
        print("docs/TOOL_REFERENCE.md is current")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
