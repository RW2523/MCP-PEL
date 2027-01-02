"""The Ollama adapter (P4): MCP-PEL's own Ollama container, its own model copy.

- Start and stop run the reviewed profile with a fixed argument list; nothing else about the
  container can be chosen at run time. The profile is ``deploy/model-profiles/ollama.sh``
  (Docker) or, in orchestrated mode, ``deploy/k3s/apps/ollama.sh`` (K3s, E6): same interface,
  same 127.0.0.1 port.
- Readiness includes **model identity**: a model is usable only if Ollama reports exactly the
  manifest digest recorded in ``deploy/model-profiles/ollama-models.lock.json``.
- ``execute`` offers two operations, ``chat`` and ``embed``, only for allowlisted models, with
  bounded inputs and outputs, and only with an execution grant. Pull, push, create, copy and
  delete are never called; the container has no internet route and a read-only model store.
- The base URL must be loopback.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx2
from pydantic import Field, ValidationError

from pel_core import loopback
from pel_core.adapters import live
from pel_core.adapters.base import AdapterCanceled, AdapterRefused
from pel_core.adapters.contracts import (
    AdapterManifest,
    CompatibilityReport,
    HealthStatus,
    RunResult,
)
from pel_core.adapters.manifests import load_manifest
from pel_core.jobs.grants import SignedGrant
from pel_core.orchestration import app_profile
from pel_core.schemas import Contract

REPO = Path(__file__).resolve().parents[3]
MANIFEST = REPO / "adapters" / "manifests" / "ollama.toml"
PROFILE = REPO / "deploy" / "model-profiles" / "ollama.sh"
LOCK = REPO / "deploy" / "model-profiles" / "ollama-models.lock.json"
_LOOPBACK = re.compile(r"^http://127\.0\.0\.1:(\d{4,5})$")
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
PRELOAD_SECONDS = 300.0
"""Loading Qwen4 from disk took 67 to 105 s on this Spark."""
WARM_UP = "Count the boats, then say ready.\n" + "\n".join(
    f"Day {n}: {n * 37 % 101} boats, {n * 53 % 89} lamps, {n * 71 % 97} ropes in harbour {n % 9}."
    for n in range(1, 111)
)
"""Fixed made-up text, about as long as a request from the chat; never anybody's words."""


class ChatMessage(Contract):
    role: Literal["system", "user", "assistant"]
    content: Annotated[str, Field(max_length=32_000)]
    images: Annotated[
        tuple[Annotated[str, Field(max_length=12_000_000)], ...], Field(max_length=4)
    ] = ()
    """Base64 images, for models whose manifest has a vision projector."""


class ChatParameters(Contract):
    model: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}:[a-z0-9][a-z0-9._-]{0,63}$")]
    messages: Annotated[tuple[ChatMessage, ...], Field(min_length=1, max_length=16)]
    max_tokens: Annotated[int, Field(ge=1, le=4096)] = 512
    temperature: Annotated[float, Field(ge=0, le=2)] = 0.0
    think: bool = False
    format: dict[str, Any] | None = None
    """A JSON Schema for structured output (Ollama ``format``)."""


class EmbedParameters(Contract):
    model: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9._-]{0,63}:[a-z0-9][a-z0-9._-]{0,63}$")]
    input: Annotated[
        tuple[Annotated[str, Field(max_length=8_000)], ...], Field(min_length=1, max_length=64)
    ]


def load_lock(path: Path = LOCK) -> dict[str, dict[str, Any]]:
    document = json.loads(path.read_text())
    return dict(document["models"])


class OllamaAdapter:
    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11435",
        lock: Mapping[str, Mapping[str, Any]] | None = None,
        transport: httpx2.BaseTransport | None = None,
        profile: Path | None = None,
        manifest: AdapterManifest | None = None,
        startup_poll: float = 0.5,
    ) -> None:
        if _LOOPBACK.fullmatch(base_url) is None:
            raise ValueError("the Ollama adapter talks to loopback only")
        self._base = base_url
        self._lock = {name: dict(entry) for name, entry in (lock or load_lock()).items()}
        self._transport = transport
        self._profile = profile or app_profile("ollama")
        self._manifest = manifest or load_manifest(MANIFEST)
        self._poll = startup_poll

    # --- helpers --------------------------------------------------------------------

    def _client(self, timeout: float) -> httpx2.Client:
        return loopback.client(transport=self._transport, timeout=timeout)

    def _get(self, path: str, timeout: float = 5.0) -> dict[str, Any]:
        with self._client(timeout) as http:
            response = http.get(self._base + path)
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise AdapterRefused("backend_unhealthy")
        return dict(response.json())

    def _post(self, path: str, body: dict[str, Any], timeout: float) -> dict[str, Any]:
        with self._client(timeout) as http:
            response = http.post(self._base + path, json=body)
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise AdapterRefused("backend_error")
        return dict(response.json())

    def verified_models(self) -> set[str]:
        """Allowlisted models whose served manifest digest matches the lock file."""
        served = {m.get("name"): m.get("digest") for m in self._get("/api/tags").get("models", [])}
        return {
            name for name, entry in self._lock.items()
            if served.get(name) == entry["manifest_sha256"]
        }  # fmt: skip

    def has_vision(self, model: str) -> bool:
        return "projector" in self._lock.get(model, {}).get("layers", {})

    # --- the adapter contract -----------------------------------------------------------

    def manifest(self) -> AdapterManifest:
        return self._manifest

    def check_compatibility(self) -> CompatibilityReport:
        reasons = []
        if not self._profile.is_file():
            reasons.append("profile_missing")
        if not self._lock:
            reasons.append("no_models_approved")
        return CompatibilityReport(compatible=not reasons, reasons=tuple(reasons))

    def start(self) -> None:
        if self.health().healthy:
            return
        subprocess.run(  # noqa: S603 - fixed argv to a reviewed profile in this repository
            [str(self._profile), "start"], check=True, capture_output=True, timeout=120
        )
        deadline = time.monotonic() + self._manifest.lifecycle.startup_timeout_seconds
        while time.monotonic() < deadline:
            if self.health().healthy:
                return
            time.sleep(self._poll)

    def health(self) -> HealthStatus:
        try:
            self._get("/api/version", timeout=2.0)
            if self.verified_models() != set(self._lock):
                return HealthStatus(healthy=False, detail="model_identity_mismatch")
        except (httpx2.HTTPError, AdapterRefused, ValueError):
            return HealthStatus(healthy=False, detail="not_running")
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
        if grant is None:
            raise AdapterRefused("no_grant")
        try:
            if operation == "ollama.chat":
                chat = ChatParameters.model_validate(dict(parameters), strict=False)
                return self._chat(chat, should_cancel)
            if operation == "ollama.embed":
                return self._embed(EmbedParameters.model_validate(dict(parameters), strict=False))
        except ValidationError:
            raise AdapterRefused("invalid_parameters") from None
        except (httpx2.HTTPError, ValueError):
            # Not running, gone mid-call or answering nonsense: a typed refusal, never a raw
            # transport error (the shared contract, blueprint G02; found when it first ran here).
            raise AdapterRefused("backend_unhealthy") from None
        raise AdapterRefused("unknown_operation")

    def _check_model(self, model: str) -> None:
        if model not in self._lock:
            raise AdapterRefused("model_not_allowed")

    def _chat(self, request: ChatParameters, should_cancel: Callable[[], bool]) -> RunResult:
        """Streams, so a cancellation is seen between tokens; closing the stream makes Ollama
        stop generating. (During model load and prompt processing no tokens arrive, so a
        cancellation then is seen at the first token.)"""
        self._check_model(request.model)
        if any(m.images for m in request.messages) and not self.has_vision(request.model):
            raise AdapterRefused("model_has_no_vision")
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [
                {
                    "role": m.role,
                    "content": m.content,
                    **({"images": list(m.images)} if m.images else {}),
                }
                for m in request.messages
            ],
            "stream": True,
            "think": request.think,
            "options": {"temperature": request.temperature, "num_predict": request.max_tokens},
        }
        if request.format is not None:
            body["format"] = request.format
        parts: list[str] = []
        size = 0
        final: dict[str, Any] = {}
        started = time.monotonic()
        first: float | None = None  # F2: timed like the other engines (time to first content)
        with (
            self._client(600) as http,
            http.stream("POST", self._base + "/api/chat", json=body) as response,
        ):
            if response.status_code != 200:
                raise AdapterRefused("backend_error")
            for line in response.iter_lines():
                if should_cancel():
                    raise AdapterCanceled
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if not isinstance(chunk, dict) or "error" in chunk:
                    raise AdapterRefused("backend_error")
                piece = str((chunk.get("message") or {}).get("content", ""))
                size += len(piece.encode())
                if size > MAX_RESPONSE_BYTES:
                    raise AdapterRefused("output_too_large")
                if piece and first is None:
                    first = time.monotonic() - started
                parts.append(piece)
                live.emit(piece)
                if chunk.get("done"):
                    final = chunk
                    break
        if not final:
            raise AdapterRefused("backend_error")
        return RunResult(
            output={
                "text": "".join(parts),
                "model": request.model,
                "prompt_tokens": int(final.get("prompt_eval_count") or 0),
                "completion_tokens": int(final.get("eval_count") or 0),
                "total_seconds": round(float(final.get("total_duration") or 0) / 1e9, 3),
                "latency_seconds": round(time.monotonic() - started, 3),
                "first_token_seconds": None if first is None else round(first, 3),
            }
        )

    def _embed(self, request: EmbedParameters) -> RunResult:
        self._check_model(request.model)
        reply = self._post(
            "/api/embed", {"model": request.model, "input": list(request.input)}, 120
        )
        vectors = reply.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(request.input):
            raise AdapterRefused("backend_error")
        return RunResult(output={"model": request.model, "embeddings": vectors})

    def preload(self, model: str) -> bool:
        """Load an approved model and let it answer ``WARM_UP`` once (ADR-0061). False when it was
        loaded already. The container keeps what it loaded until the gateway stops it.

        Loading alone is not enough: the first real request afterwards took 39 s on this Spark,
        and every later one 1 to 5 s (2027-01-01). The gateway waits for that one, not a person."""
        self._check_model(model)
        if any(entry.get("name") == model for entry in self.loaded()):
            return False
        self._post("/api/chat", {"model": model, "messages": [], "stream": False}, PRELOAD_SECONDS)
        self._post(
            "/api/chat",
            {
                "model": model, "stream": False, "think": False,
                "messages": [{"role": "user", "content": WARM_UP}],
                "options": {"temperature": 0, "num_predict": 16},
            },
            PRELOAD_SECONDS,
        )  # fmt: skip
        return True

    def loaded(self) -> list[dict[str, Any]]:
        """What Ollama has loaded now, with its memory use (``/api/ps``)."""
        return list(self._get("/api/ps").get("models", []))
