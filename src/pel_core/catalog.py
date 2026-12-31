"""What MCP-PEL can offer, as the code defines it (final stabilization; R35).

One source for the generated ``docs/TOOL_REFERENCE.md`` and for the operator console's read-only
catalog screens: every tool group and the setting that enables it, the workflow templates, the
agent profiles, the data labels, the confined-step and agent-sandbox limits, the non-secret
settings and the latest PEL-Bench summaries. Definitions and measurements only: no person,
grant, prompt, document or result.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pel_core.access_requests import requestable_purposes
from pel_core.agents.profiles import load_profiles
from pel_core.bridge.config import load_servers
from pel_core.egress import load_destinations
from pel_core.policy import load_policy_set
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
from pel_core.schemas import CapabilityDefinition, SideEffectClass
from pel_core.workflows import WorkflowTemplate, load_templates
from pel_core.workflows.templates import OUTPUT_LABELS

REPO = Path(__file__).resolve().parents[2]
ALWAYS = "always (real mode)"
FORECAST_TOOLS = frozenset({
    "submit_mock_task", "generate_text", "ask", "analyze_image", "generate_image",
    "generate_structured_output",
    "index_document", "search_documents", "answer_from_documents", "run_workflow", "run_agent",
    "start_vision_session", "analyze_document", "generate_embeddings",
    "build_knowledge_graph", "answer_from_graph", "summarize_documents", "compare_documents",
    "generate_video", "generate_video_from_image",
    "transcribe_audio", "generate_audio", "start_voice_session",
    "analyze_video", "process_video", "invoke_private_api",
})  # fmt: skip
"""Job tools ``estimate_job_resources`` can forecast (the gateway uses this set)."""

Group = tuple[str, str, tuple[CapabilityDefinition, ...]]

LABELS = {
    "L0": "public: may leave the Spark (approved feeds, fixed text)",
    "L1": "released aggregate or yes/no: may be shown to the caller and sent to the owner",
    "L2": "internal: shown to the caller only, never sent out",
    "L3": "confidential: stays behind the boundary; only through approved releases",
    "L4": "restricted: individual records; never released",
}
"""Data labels, lowest to highest (blueprint section 8)."""

SETTINGS_SHOWN = (
    "strict_local", "orchestrator", "isolate_adapter_steps", "agent_sandbox",
    "enable_local_inference", "enable_documents", "enable_image_generation", "enable_viewer",
    "enable_workspace", "enable_app_api",
    "enable_live_vision", "enable_speech", "enable_agents", "enable_egress", "enable_automation",
    "enable_mock_jobs", "min_free_disk_mib",
)  # fmt: skip
"""Non-secret settings the console shows. Never a path to a secret, a URL or a key."""


def base_groups(root: Path = REPO) -> list[Group]:
    destinations = load_destinations(root / "egress" / "destinations_v1.toml")
    feeds = sorted(d.id for d in destinations.values() if d.kind == "feed")
    return [
        ("Private data", "always; `list_capabilities` and `compute_privately` also in test mode",
         (*BUILTIN_CAPABILITIES, *PREDICATE_CAPABILITIES)),
        ("Jobs",
         "always (real mode); `submit_mock_task` only with `PEL_ENABLE_MOCK_JOBS` "
         "(tests and drills)", JOB_CAPABILITIES),
        ("Private files", ALWAYS, ARTIFACT_CAPABILITIES),
        ("Local inference (Ollama)", "`PEL_ENABLE_LOCAL_INFERENCE`",
         (*INFERENCE_CAPABILITIES, *VISION_CAPABILITIES, *EMBEDDING_CAPABILITIES)),
        ("Document analysis", ALWAYS + ", in confined steps; a scan also needs local inference "
         "(ADR-0033)", ANALYSIS_CAPABILITIES),
        ("Planner (Qwen4 on vLLM)", "`PEL_ENABLE_LOCAL_INFERENCE`", PLANNER_CAPABILITIES),
        ("Inference backends", "`PEL_ENABLE_LOCAL_INFERENCE`; the suites need Ollama or "
         "TensorRT-LLM installed (ADR-0034)", (*BACKEND_CAPABILITIES, *SUITE_CAPABILITIES)),
        ("Image generation (ComfyUI)",
         "`PEL_ENABLE_LOCAL_INFERENCE` and `PEL_ENABLE_IMAGE_GENERATION`",
         IMAGE_GENERATION_CAPABILITIES),
        ("Document search (Qdrant)", "`PEL_ENABLE_LOCAL_INFERENCE` and `PEL_ENABLE_DOCUMENTS`",
         DOCUMENT_CAPABILITIES),
        ("Document collections, summaries and comparisons",
         "`PEL_ENABLE_LOCAL_INFERENCE` and `PEL_ENABLE_DOCUMENTS` (ADR-0054, ADR-0056)",
         COLLECTION_CAPABILITIES),
        ("Video generation (ComfyUI, Wan 2.2)",
         "`PEL_ENABLE_LOCAL_INFERENCE`, `PEL_ENABLE_IMAGE_GENERATION` and the Wan 2.2 files "
         "(ADR-0038)", VIDEO_CAPABILITIES),
        ("Knowledge graph (PostgreSQL)",
         "`PEL_ENABLE_LOCAL_INFERENCE` and `PEL_ENABLE_DOCUMENTS` (ADR-0037)",
         KNOWLEDGE_CAPABILITIES),
        ("Live vision",
         "`PEL_ENABLE_LOCAL_INFERENCE`, `PEL_ENABLE_VIEWER` and `PEL_ENABLE_LIVE_VISION`",
         LIVE_VISION_CAPABILITIES),
        ("Recorded video", ALWAYS + ", where ffmpeg is installed; `analyze_video` also needs "
         "`PEL_ENABLE_LOCAL_INFERENCE` (ADR-0051)", RECORDED_VIDEO_CAPABILITIES),
        ("Private applications", "`PEL_ENABLE_PRIVATE_APIS` and a reviewed file in "
         "`private_apis/` (ADR-0052)", private_api_capabilities({})),
        ("Speech and voice",
         "`PEL_ENABLE_SPEECH` and the reviewed speech files; voice sessions also need "
         "`PEL_ENABLE_WORKSPACE` (ADR-0050)", SPEECH_CAPABILITIES),
        ("Coder changes", "agents on, a coder profile and a repository registry (ADR-0023)",
         (apply_code_change_capability(),)),
        ("Presentations", "always (real mode), with the confined sandbox (ADR-0025)",
         (EXTRACT_PRESENTATION,)),
        ("Self-service", ALWAYS + "; each answers about the caller only (ADR-0033)",
         (*SELF_SERVICE_CAPABILITIES, PREVIEW_EXECUTION)),
        ("Access requests", ALWAYS + "; the owner decides with `pelctl` (ADR-0033)",
         access_capabilities(sorted(requestable_purposes(load_policy_set(root / "policies"))))),
        ("Egress: news, notifications, calendar",
         "`PEL_ENABLE_EGRESS`; the chat and calendar from the owner egress file (ADR-0027)",
         (news_capability(feeds), SEND_AGENT_NOTIFICATION, PROPOSE_MEETING_TIMES)),
        ("Computer automation (simulated target)",
         "`PEL_ENABLE_AUTOMATION` and a reviewed file in `automation/targets/` (ADR-0048)",
         AUTOMATION_CAPABILITIES),
        ("Bridged MCP servers", "`PEL_ENABLE_BRIDGE`, a reviewed file in `bridge/servers/` and a "
         "Cedar permit per tool (ADR-0043)",
         tuple(t.capability() for server in load_servers(root / "bridge" / "servers").values()
               for t in server.tools)),
    ]  # fmt: skip


def templates_and_profiles(groups: list[Group], root: Path = REPO) -> tuple[Any, Any]:
    capabilities = {c.name: c for group in groups for c in group[2]}
    templates = load_templates(root / "workflows", capabilities, skip_unavailable=True)
    profiles = load_profiles(root / "agents", frozenset(capabilities), skip_unavailable=True)
    return templates, profiles


def all_groups(root: Path = REPO) -> tuple[list[Group], Any, Any]:
    """Every tool group, with the templates and profiles they make available."""
    base = base_groups(root)
    templates, profiles = templates_and_profiles(base, root)
    named = {c.name for g in base for c in g[2]}
    schedulable = {c.name: c.input_schema for g in base for c in g[2]} | {
        c.name: c.input_schema
        for c in (*workflow_capabilities(templates), *agent_capabilities(profiles))
    }
    # Mark open-world hints over everything at once, as the gateway does: run_workflow and
    # schedule_task reach out when something they can start does.
    tools = (*(c for g in base for c in g[2]), *workflow_capabilities(templates),
             *agent_capabilities(profiles), *schedule_capabilities(schedulable))  # fmt: skip
    marked = {c.name: c for c in mark_open_world(tools, templates)}

    def final(definitions: tuple[CapabilityDefinition, ...]) -> tuple[CapabilityDefinition, ...]:
        return tuple(marked[d.name] for d in definitions)

    groups = [
        *[(title, enabled_by, final(definitions)) for title, enabled_by, definitions in base],
        ("Workflows", "templates in `workflows/` that need only enabled tools",
         final(workflow_capabilities(templates))),
        ("Agents", "`PEL_ENABLE_AGENTS`, the planner, and profiles in `agents/`",
         final(agent_capabilities(profiles))),
        ("Resource estimates", "whenever a job tool is offered (ADR-0026)",
         (estimate_capability(sorted(named & FORECAST_TOOLS)),)),
        ("Schedules", "whenever a schedulable tool is offered (ADR-0025)",
         final(schedule_capabilities(schedulable))),
    ]  # fmt: skip
    return groups, templates, profiles


SCOPE_GROUPS = {
    "Private data": "private_data", "Jobs": "jobs", "Private files": "private_files",
    "Local inference (Ollama)": "local_inference", "Document analysis": "document_analysis",
    "Planner (Qwen4 on vLLM)": "planner", "Inference backends": "inference_backends",
    "Image generation (ComfyUI)": "image_generation",
    "Document search (Qdrant)": "document_search",
    "Document collections, summaries and comparisons": "document_collections",
    "Video generation (ComfyUI, Wan 2.2)": "video_generation",
    "Knowledge graph (PostgreSQL)": "knowledge_graph", "Live vision": "live_vision",
    "Speech and voice": "speech", "Recorded video": "recorded_video",
    "Private applications": "private_apis",
    "Coder changes": "coder_changes", "Presentations": "presentations",
    "Self-service": "self_service", "Access requests": "access_requests",
    "Egress: news, notifications, calendar": "egress", "Bridged MCP servers": "bridged_servers",
    "Computer automation (simulated target)": "automation",
    "Workflows": "workflows", "Agents": "agents", "Resource estimates": "resource_estimates",
    "Schedules": "schedules",
}  # fmt: skip
"""Each tool group's stable scope name for applications (ADR-0045): an app is allowed
``<name>:read`` (tools without side effects) and/or ``<name>:write`` (the others). A renamed
group keeps its scope name here."""


def tool_scopes(root: Path = REPO) -> dict[str, str]:
    """Tool name → its group's scope name, for every tool the catalog knows."""
    groups, _, _ = all_groups(root)
    return {c.name: SCOPE_GROUPS[title] for title, _, defined in groups for c in defined}


_SCHEDULABLE = ("run_workflow", "run_agent", "ask", "generate_text")
"""Mirrors ``pel_core.schedules.SCHEDULABLE`` (a unit test keeps them equal)."""


def mark_open_world(
    capabilities: tuple[CapabilityDefinition, ...], templates: Mapping[str, WorkflowTemplate]
) -> tuple[CapabilityDefinition, ...]:
    """``run_workflow`` and ``schedule_task`` reach beyond the Spark when something they can start
    does: a template step that uses an egress tool or notifies the owner, or a schedulable tool
    that does. The hint follows the loaded templates and tools; it never grants anything."""
    reaching = {c.name for c in capabilities if c.open_world}
    workflow = any(
        node.capability in reaching or node.capability == "send_agent_notification"
        for template in templates.values() for node in template.nodes
    )  # fmt: skip
    if workflow:
        reaching.add("run_workflow")
    marked = []
    for c in capabilities:
        schedules_reach = c.name == "schedule_task" and bool(reaching.intersection(_SCHEDULABLE))
        if (c.name == "run_workflow" and workflow) or schedules_reach:
            c = c.model_copy(update={"open_world": True})
        marked.append(c)
    return tuple(marked)


def kind(definition: CapabilityDefinition) -> str:
    if definition.side_effect is SideEffectClass.NONE:
        return "read-only"
    return "write, destructive" if definition.destructive else "write"


def _benchmarks(bench_dir: Path) -> list[dict[str, Any]]:
    """The newest PEL-Bench report in each run folder: its summary numbers only."""
    found: list[dict[str, Any]] = []
    if not bench_dir.is_dir():
        return found
    for folder in sorted(p for p in bench_dir.iterdir() if p.is_dir()):
        reports = sorted(folder.glob("*.json"))
        if not reports:
            continue
        try:
            data = json.loads(reports[-1].read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        summary = data.get("summary", data) if isinstance(data, dict) else {}
        numbers = {k: v for k, v in summary.items()
                   if isinstance(v, int | float) and not isinstance(v, bool)}  # fmt: skip
        found.append({"run": folder.name, "report": reports[-1].name,
                      "model_id": str(summary.get("model_id", "unknown"))[:80],
                      "metrics": numbers})  # fmt: skip
    return found


def catalog(settings: Any, root: Path = REPO) -> dict[str, Any]:
    """The console's read-only catalog: definitions, limits and summaries (no data)."""
    from pel_core.sandbox.isolated_adapter import STEP_LIMITS, StepLimits

    groups, templates, profiles = all_groups(root)
    tools = [
        {"name": d.name, "version": d.version, "group": title, "enabled_by": enabled_by,
         "kind": kind(d), "open_world": d.open_world, "description": d.description,
         "output_label": OUTPUT_LABELS.get(d.name, "inherits its inputs")}
        for title, enabled_by, definitions in groups for d in definitions
    ]  # fmt: skip
    workflows = [
        {"id": t.id, "version": t.version, "description": t.description,
         "steps": [n.capability for n in t.nodes], "max_parallel": t.max_parallel,
         "standing_approval_days": t.standing_approval_days}
        for t in templates.values()
    ]  # fmt: skip
    agents = [
        {"key": p.key, "description": p.description, "tools": list(p.tools),
         "max_turns": p.max_turns, "max_seconds": p.max_seconds, "coding": p.coding,
         "compute_memory_mib": p.compute_memory_mib}
        for p in profiles.values()
    ]  # fmt: skip
    limits = {app: vars(STEP_LIMITS.get(app, StepLimits())) for app in sorted(STEP_LIMITS)}
    shown: Mapping[str, Any] = {name: getattr(settings, name, None) for name in SETTINGS_SHOWN}
    return {
        "tools": tools,
        "workflows": workflows,
        "agents": agents,
        "labels": LABELS,
        "sandbox": {
            "agent_sandbox": shown.get("agent_sandbox"),
            "isolate_adapter_steps": shown.get("isolate_adapter_steps"),
            "step_limits": limits,
        },
        "settings": {
            k: v if isinstance(v, bool | int | str) or v is None else str(v)
            for k, v in shown.items()
        },
        "benchmarks": _benchmarks(root / "var" / "bench"),
    }
