"""Adapter manifests tell the truth about their adapters (stabilization R16).

The manifests (blueprint 12.3) are the reviewed description of each application. Several of
their fields were never read by code, and two capability names were not real tools, so a
manifest could drift from what actually runs. These checks tie every field to the code or the
profile that implements it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from pel_core.adapters.manifests import load_manifest

ROOT = Path(__file__).resolve().parents[2]
REAL = {
    "ollama": ("ollama.sh", "ollama.py"),
    "vllm-qwen4": ("qwen4-35b-a3b-fp8.sh", "vllm.py"),
    "comfyui": ("comfyui.sh", "comfyui.py"),
    "trtllm-qwen3-8b": ("trtllm-qwen3-8b-fp8.sh", "trtllm.py"),  # F2 (ADR-0034)
}
TOOLS = {
    "list_capabilities", "compute_privately", "compare_privately", "submit_mock_task",
    "get_job_status", "cancel_job", "get_job_result", "store_artifact", "list_artifacts",
    "delete_artifact", "generate_text", "analyze_image", "ask", "index_document",
    "search_documents", "answer_from_documents", "list_documents", "delete_document",
    "generate_image", "run_workflow", "list_workflows", "run_agent", "list_agents",
    "analyze_document", "generate_embeddings",  # F1 (ADR-0033)
    "benchmark_model", "evaluate_model",  # F2 (ADR-0034)
    "build_knowledge_graph", "answer_from_graph",  # W3 (ADR-0037)
    "generate_structured_output",  # ADR-0047
    "generate_video", "generate_video_from_image",  # W3 (ADR-0038)
    "analyze_video",  # ADR-0051
    "summarize_documents", "compare_documents",  # ADR-0056
}  # fmt: skip
LABELS = {"proposed", "mock-tested", "device-verified", "unsupported", "deferred"}


@pytest.mark.parametrize("app_id", sorted(REAL))
def test_a_manifest_matches_its_profile_and_adapter(app_id: str) -> None:
    profile_name, adapter_name = REAL[app_id]
    manifest = load_manifest(ROOT / "adapters/manifests" / f"{app_id}.toml")
    profile = (ROOT / "deploy/model-profiles" / profile_name).read_text()
    adapter = (ROOT / "src/pel_core/adapters" / adapter_name).read_text()
    image = re.search(r"^IMAGE=\S*?(sha256:[0-9a-f]{64})$", profile, re.M)
    assert image is not None
    assert manifest.runtime.image_digest == image.group(1)  # the pinned image is the one run
    assert f'"{manifest.health.path}"' in adapter  # the health path is the one checked
    assert manifest.lifecycle.startup_mode == "on_demand"  # the only mode the lifecycle runs
    assert manifest.security.network_mode == "restricted"
    assert "NETWORK=mcp-pel-noegress" in profile  # restricted means no outbound route
    assert manifest.support in LABELS


@pytest.mark.parametrize("app_id", sorted(REAL))
def test_manifest_capabilities_are_real_tools(app_id: str) -> None:
    manifest = load_manifest(ROOT / "adapters/manifests" / f"{app_id}.toml")
    names = [c.name for c in manifest.capabilities]
    assert names
    assert set(names) <= TOOLS, sorted(set(names) - TOOLS)
