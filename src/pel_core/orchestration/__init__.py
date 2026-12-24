"""Orchestrated mode (E6, ADR-0028): where MCP-PEL's applications run.

Two modes, one MCP-PEL:

- ``standalone`` (the default): each application runs from its reviewed Docker profile.
- ``k3s``: an application with a reviewed K3s profile runs as a Deployment in the owner-installed,
  locked-down K3s (``deploy/k3s``); the others keep their Docker profile.

Nothing else differs. A profile has the same ``start | stop | status`` interface in both modes,
and the adapter still talks to the same 127.0.0.1 port, so the adapters, the lifecycle manager,
the durable jobs, the policies and their tests are the same. Job workers stay inside the
gateway in both modes: there is one job lifecycle, never a second queue.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

REPO = Path(__file__).resolve().parents[3]

Mode = Literal["standalone", "k3s"]
Placement = Literal["docker", "k3s"]

PROFILES: dict[str, dict[str, Path]] = {
    "ollama": {
        "standalone": REPO / "deploy" / "model-profiles" / "ollama.sh",
        "k3s": REPO / "deploy" / "k3s" / "apps" / "ollama.sh",
    },
    "vllm-qwen4": {
        "standalone": REPO / "deploy" / "model-profiles" / "qwen4-35b-a3b-fp8.sh",
        "k3s": REPO / "deploy" / "k3s" / "apps" / "vllm-qwen4.sh",
    },
    "comfyui": {
        "standalone": REPO / "deploy" / "model-profiles" / "comfyui.sh",
        "k3s": REPO / "deploy" / "k3s" / "apps" / "comfyui.sh",
    },
    "vllm-qwen36": {"standalone": REPO / "deploy" / "model-profiles" / "qwen36-35b-a3b-fp8.sh"},
    # F2 (ADR-0034): Docker in both modes. A K3s profile would need the owner to import the
    # 35.6 GB image into K3s; evaluated, not adopted.
    "trtllm-qwen3-8b": {
        "standalone": REPO / "deploy" / "model-profiles" / "trtllm-qwen3-8b-fp8.sh"
    },
}
"""Reviewed profiles per application and mode. Adding a K3s profile is a reviewed change: its
manifest must pass the admission policy ``mcp-pel-pods``, and its image must be imported by the
owner's install (only ``mcp-pel.local/`` images exist in the cluster)."""


def placement(app: str, mode: Mode) -> Placement:
    """Where ``app`` runs in ``mode``."""
    return "k3s" if mode == "k3s" and "k3s" in PROFILES.get(app, {}) else "docker"


def app_profile(app: str, mode: Mode | None = None) -> Path:
    """The reviewed profile of ``app`` for ``mode`` (default: the configured mode)."""
    if app not in PROFILES:
        raise KeyError(app)
    chosen = configured_mode() if mode is None else mode
    return PROFILES[app]["k3s" if placement(app, chosen) == "k3s" else "standalone"]


def configured_mode() -> Mode:
    """The operator's choice: ``PEL_ORCHESTRATOR`` from the environment or the operator file."""
    from pel_core.settings import Settings  # late: settings is heavier than this module

    return Settings.from_operator_file().orchestrator
