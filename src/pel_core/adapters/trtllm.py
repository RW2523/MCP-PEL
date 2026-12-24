"""The TensorRT-LLM adapter (F2, ADR-0034): MCP-PEL's own ``trtllm-serve`` container serving one
reviewed, pre-quantized model.

It is the vLLM adapter's contract with a different server behind it:

- start and stop run the reviewed profile with a fixed argument list; the profile refuses to
  start unless every model file matches its reviewed SHA-256 list, and runs the container without
  root, capabilities or an outbound route, on loopback only;
- readiness includes identity: ``/health`` must answer and ``/v1/models`` must list exactly the
  served model;
- ``execute`` offers ``llm.structured`` and ``llm.chat`` through the same model-agnostic
  ``OpenAICompatibleBackend``, only with an execution grant, always with thinking off: the
  server runs without a reasoning parser (with one, TensorRT-LLM makes the model think before
  every JSON-schema answer), so a thinking request would put reasoning into the answer;
- the base URL must be loopback.

Source: NVIDIA's ``nvidia/trt-llm`` Spark playbook (dgx-spark-playbooks @ c2de3cef), adapted as
recorded in ``docs/references/APPLICATION_INTEGRATION_GUIDE.md``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx2

from pel_core.adapters.contracts import HealthStatus, RunResult
from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.vllm import REPO, VllmAdapter
from pel_core.jobs.grants import SignedGrant

APP = "trtllm-qwen3-8b"
MANIFEST = REPO / "adapters" / "manifests" / "trtllm-qwen3-8b.toml"
PROFILE = REPO / "deploy" / "model-profiles" / "trtllm-qwen3-8b-fp8.sh"
WEIGHTS = Path.home() / ".local" / "share" / "mcp-pel" / "models" / "Qwen3-8B-FP8"
SERVED = "qwen3-8b-fp8"
PORT = 8355
QWEN3_NO_THINKING: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": False}}


class TrtllmAdapter(VllmAdapter):
    def __init__(self, **overrides: Any) -> None:
        settings: dict[str, Any] = {
            "base_url": f"http://127.0.0.1:{PORT}",
            "served_model": SERVED,
            "extra_body": QWEN3_NO_THINKING,
            "profile": PROFILE,
            # No model code at this revision: only the configuration, tokenizer and weight files
            # are pinned, and the profile refuses any Python file in the model directory.
            "reviewed_files": ("config.sha256",),
            "weights": WEIGHTS,
        }
        settings |= overrides
        if "manifest" not in settings:
            settings["manifest"] = load_manifest(MANIFEST)
        super().__init__(**settings)

    def health(self) -> HealthStatus:
        """``trtllm-serve`` lists its model by served name only (no ``root`` field)."""
        try:
            if self._get("/health").status_code != 200:
                return HealthStatus(healthy=False, detail="not_ready")
            models = self._get("/v1/models")
            served = [m.get("id") for m in models.json().get("data", []) if isinstance(m, dict)]
        except (httpx2.HTTPError, ValueError, AttributeError):
            return HealthStatus(healthy=False, detail="not_running")
        if served != [self._served]:
            return HealthStatus(healthy=False, detail="model_identity_mismatch")
        return HealthStatus(healthy=True)

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> RunResult:
        return super().execute(
            operation, {**parameters, "thinking": False}, grant, should_cancel=should_cancel
        )
