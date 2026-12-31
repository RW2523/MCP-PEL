"""docs/TOOL_REFERENCE.md is generated from the code and matches it (stabilization R10/R50)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVERY_TOOL = {
    "list_capabilities", "compute_privately", "compare_privately", "submit_mock_task",
    "get_job_status", "cancel_job", "get_job_result", "store_artifact", "list_artifacts",
    "delete_artifact", "generate_text", "analyze_image", "ask", "index_document",
    "search_documents", "answer_from_documents", "list_documents", "delete_document",
    "generate_image", "run_workflow", "list_workflows", "run_agent", "list_agents",
    "apply_code_change", "start_vision_session", "get_vision_observations",
    "update_vision_session", "stop_vision_session", "schedule_task", "list_schedules",
    "cancel_schedule", "extract_presentation", "estimate_job_resources", "read_news_feeds",
    "send_agent_notification", "propose_meeting_times",
    # F1 (ADR-0033)
    "get_my_permissions", "get_disclosure_status", "verify_receipt", "list_models",
    "get_model_status", "get_system_status", "preview_execution", "validate_workflow",
    "request_access", "get_access_status", "analyze_document", "generate_embeddings",
    "list_inference_backends", "compare_inference_backends", "benchmark_model", "evaluate_model",
    "build_knowledge_graph", "query_knowledge_graph", "answer_from_graph",  # W3 (ADR-0037)
    "export_knowledge_graph", "generate_structured_output",  # ADR-0046, ADR-0047
    "generate_video", "generate_video_from_image", "list_video_workflows",  # W3 (ADR-0038)
    "list_my_jobs", "list_my_approvals",  # W4 (ADR-0039)
    "list_automation_targets", "execute_browser_task", "get_computer_session",  # N1 (ADR-0048)
    "stop_computer_session",
    "transcribe_audio", "generate_audio", "start_voice_session", "stop_voice_session",  # A1
    "analyze_video", "process_video",  # ADR-0051
    "list_private_apis", "invoke_private_api",  # ADR-0052
    "create_collection", "update_collection", "list_collections", "delete_collection",  # ADR-0054
    "summarize_documents", "compare_documents", "delete_knowledge_graph",  # ADR-0056, ADR-0057
}  # fmt: skip


def test_the_tool_reference_matches_the_code() -> None:
    spec = importlib.util.spec_from_file_location(
        "tool_reference", ROOT / "tools/tool_reference.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    text = module.render()
    assert (ROOT / "docs/TOOL_REFERENCE.md").read_text(encoding="utf-8") == text
    listed = {line.split("`")[1] for line in text.splitlines() if line.startswith("### `")}
    assert listed == EVERY_TOOL
