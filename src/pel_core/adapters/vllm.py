"""The vLLM adapter (P4.4): MCP-PEL's own vLLM container serving one reviewed model.

- Start and stop run the reviewed profile with a fixed argument list. The profile refuses to
  start unless the model's code, configuration and tokenizer files match their reviewed SHA-256
  lists, and runs the container without root, capabilities or an internet route.
- The planner may run with reviewed speed switches (ADR-0059), started by a second profile with
  the same hardening. A tuned start that fails falls back to the validated profile, and stays
  there until the gateway restarts.
- Readiness includes identity: ``/health`` must answer and ``/v1/models`` must list exactly the
  served model, rooted at the reviewed weights path. A tuned server has its variant in that
  path, so it is never taken for the validated one, nor the other way round.
- ``execute`` offers two operations through the model-agnostic ``OpenAICompatibleBackend``, only
  with an execution grant: ``llm.structured`` (one JSON object conforming to a schema) and
  ``llm.chat`` (plain text, streamed so the first token is timed; F2, ADR-0034).
- The base URL must be loopback.
"""

from __future__ import annotations

import logging
import re
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx2
from pydantic import ValidationError

from pel_core import loopback
from pel_core.adapters.base import AdapterCanceled, AdapterRefused
from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
)
from pel_core.adapters.manifests import load_manifest
from pel_core.adapters.vllm_switches import model_root, parse_switches, variant
from pel_core.inference import InferenceError, StructuredRequest, TextRequest
from pel_core.inference.openai_compat import OpenAICompatibleBackend
from pel_core.jobs.grants import SignedGrant

REPO = Path(__file__).resolve().parents[3]
MANIFEST = REPO / "adapters" / "manifests" / "vllm-qwen4.toml"
PROFILE = REPO / "deploy" / "model-profiles" / "qwen4-35b-a3b-fp8.sh"
TUNED_PROFILE = REPO / "deploy" / "model-profiles" / "tuned-qwen4-35b-a3b-fp8.sh"
WEIGHTS = Path.home() / ".local" / "share" / "mcp-pel" / "models" / "Qwen4-35B-A3B-FP8"
SERVED = "qwen4-35b-a3b-fp8"
QWEN36_PROFILE = REPO / "deploy" / "model-profiles" / "qwen36-35b-a3b-fp8.sh"
QWEN36_WEIGHTS = Path.home() / ".local" / "share" / "mcp-pel" / "models" / "Qwen3.6-35B-A3B-FP8"
QWEN36_SERVED = "qwen3.6-35b-a3b-fp8"
QWEN36_MANIFEST = REPO / "adapters" / "manifests" / "vllm-qwen36.toml"
_logger = logging.getLogger("pel.adapters")
_LOOPBACK = re.compile(r"^http://127\.0\.0\.1:(\d{4,5})$")

OPERATIONS: dict[str, type[StructuredRequest] | type[TextRequest]] = {
    "llm.structured": StructuredRequest,
    "llm.chat": TextRequest,
}
"""The operations every OpenAI-compatible model server adapter offers (vLLM, TensorRT-LLM)."""

QWEN4_NO_THINKING: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": False}}
"""Planning runs with thinking off by default (PEL-Bench v2: same safety, lower latency)."""


class VllmAdapter:
    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8000",
        served_model: str = SERVED,
        extra_body: Mapping[str, Any] | None = None,
        profile: Path = PROFILE,
        reviewed_profile: Path | None = None,
        reviewed_files: tuple[str, ...] = ("code.sha256", "config.sha256"),
        weights: Path = WEIGHTS,
        manifest: AdapterManifest | None = None,
        transport: httpx2.BaseTransport | None = None,
        startup_poll: float = 2.0,
        switches: tuple[str, ...] = (),
        tuned_profile: Path = TUNED_PROFILE,
    ) -> None:
        if _LOOPBACK.fullmatch(base_url) is None:
            raise ValueError("the vLLM adapter talks to loopback only")
        self._base = base_url
        self._served = served_model
        self._extra_body = dict(QWEN4_NO_THINKING if extra_body is None else extra_body)
        self._profile = profile
        self._reviewed = reviewed_profile or profile
        """The profile whose reviewed hashes apply: the K3s profile (E6) checks the Docker
        profile's hash files before it applies its Deployment."""
        self._reviewed_files = reviewed_files
        self._weights = weights
        self._manifest = manifest or load_manifest(MANIFEST)
        self._transport = transport
        self._poll = startup_poll
        self._switches = parse_switches(switches)
        """The speed switches in use now: none once a tuned start has failed."""
        self._tuned = bool(self._switches)
        self._tuned_profile = tuned_profile

    @property
    def variant(self) -> str | None:
        """Which configuration runs, for the record of starts: its switches, or ``validated``
        after a tuned start failed. None where no switch was ever chosen."""
        return variant(self._switches) if self._tuned else None

    @classmethod
    def for_app(cls, app: str, **overrides: Any) -> VllmAdapter:
        """The reviewed planner (``vllm-qwen4``) or its reviewed fallback (``vllm-qwen36``, owner
        decision 2026-12-20): same port, operation and checks; its own profile, weights, served
        name and manifest. Thinking stays off by default for both (set per task by the caller)."""
        if app == "vllm-qwen4":
            return cls(**overrides)
        if app == "vllm-qwen36":
            settings: dict[str, Any] = {
                "served_model": QWEN36_SERVED, "profile": QWEN36_PROFILE,
                "weights": QWEN36_WEIGHTS, "manifest": load_manifest(QWEN36_MANIFEST),
                # Qwen3.6 ships no model code: only its configuration is pinned, and its profile
                # refuses any Python file in the model directory.
                "reviewed_files": ("config.sha256",),
            }  # fmt: skip
            return cls(**(settings | overrides))
        raise ValueError(f"no reviewed vLLM profile for {app}")

    def _get(self, path: str) -> httpx2.Response:
        with loopback.client(transport=self._transport, timeout=5.0) as http:
            return http.get(self._base + path)

    # --- the adapter contract -----------------------------------------------------------

    def manifest(self) -> AdapterManifest:
        return self._manifest

    def check_compatibility(self) -> CompatibilityReport:
        reasons = []
        if not self._profile.is_file():
            reasons.append("profile_missing")
        for suffix in self._reviewed_files:
            if not self._reviewed.with_name(f"{self._reviewed.stem}.{suffix}").is_file():
                reasons.append("reviewed_hashes_missing")
        if not (self._weights / "config.json").is_file():
            reasons.append("weights_missing")
        return CompatibilityReport(compatible=not reasons, reasons=tuple(sorted(set(reasons))))

    def start(self) -> None:
        state = self.health()
        if state.healthy:
            return
        if state.detail == "model_identity_mismatch":
            self.stop()  # our own server with another configuration, if it is ours at all
        deadline = time.monotonic() + self._manifest.lifecycle.startup_timeout_seconds
        if self._switches:
            if self._start_tuned(deadline):
                return
            _logger.warning(
                "planner did not start as %s: using the validated configuration", self.variant
            )
            self.stop()
            self._switches = ()
        subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile in this repository
            [str(self._profile), "start"], check=True, capture_output=True, timeout=120
        )
        self._wait(deadline, lambda: True)

    def _start_tuned(self, deadline: float) -> bool:
        try:
            subprocess.run(  # noqa: S603 - a reviewed profile and names from a closed list
                [str(self._tuned_profile), "start", *self._switches],
                check=True, capture_output=True, timeout=120,
            )  # fmt: skip
        except (subprocess.SubprocessError, OSError):
            return False
        return self._wait(deadline, self._container_runs)

    def _wait(self, deadline: float, alive: Callable[[], bool]) -> bool:
        while time.monotonic() < deadline:
            if self.health().healthy:
                return True
            if not alive():
                return False
            time.sleep(self._poll)
        return False

    def _container_runs(self) -> bool:
        """False once the container has gone: vLLM refused the settings, so waiting is useless."""
        try:
            shown = subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile
                [str(self._tuned_profile), "status"],
                check=False, capture_output=True, timeout=30,
            )  # fmt: skip
        except (subprocess.SubprocessError, OSError):
            return True
        return shown.returncode != 0 or bool(shown.stdout.strip())

    def health(self) -> HealthStatus:
        try:
            if self._get("/health").status_code != 200:
                return HealthStatus(healthy=False, detail="not_ready")
            models = self._get("/v1/models")
            served = [
                (m.get("id"), m.get("root"))
                for m in models.json().get("data", [])
                if isinstance(m, dict)
            ]
        except (httpx2.HTTPError, ValueError, AttributeError):
            return HealthStatus(healthy=False, detail="not_running")
        if served != [(self._served, model_root(self._served, self._switches))]:
            return HealthStatus(healthy=False, detail="model_identity_mismatch")
        return HealthStatus(healthy=True)

    def stop(self) -> None:
        subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile in this repository
            [str(self._profile), "stop"], check=False, capture_output=True, timeout=120
        )

    def execute(
        self,
        operation: str,
        parameters: Mapping[str, Any],
        grant: SignedGrant | None,
        *,
        should_cancel: Callable[[], bool] = lambda: False,
    ) -> RunResult:
        """One structured or text generation. Not cancellable mid-call (bounded by the request's
        own timeout, at most 600 s); a cancellation already requested is honoured before it
        starts."""
        if grant is None:
            raise AdapterRefused("no_grant")
        kind = OPERATIONS.get(operation)
        if kind is None:
            raise AdapterRefused("unknown_operation")
        try:
            request = kind.model_validate(dict(parameters), strict=False)
        except ValidationError:
            raise AdapterRefused("invalid_parameters") from None
        if should_cancel():
            raise AdapterCanceled
        backend = OpenAICompatibleBackend(
            base_url=f"{self._base}/v1",
            served_model=self._served,
            extra_body=self._extra_body,
            transport=self._transport,
        )
        try:
            if isinstance(request, StructuredRequest):
                result: Any = backend.generate_structured(request)
            else:
                result = backend.generate_text(request)
        except InferenceError as error:
            raise AdapterRefused(f"backend_{error.code.value.lower()}") from None
        return RunResult(output=result.model_dump(mode="json"))
