"""An OpenAI-compatible chat endpoint (vLLM, SGLang, llama.cpp server, Ollama) on loopback.

Used by PEL-Bench against a model server the operator has started (Qwen4 and Qwen3.6 were run
this way on this Spark, 2026-12-20). The gateway's planner reaches vLLM through the leased
``VllmAdapter`` instead. The base URL must be ``http://127.0.0.1:<port>/v1``: the planning model
is a private backend, never a remote service, and strict-local mode has no fallback.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping
from typing import Any

import httpx2

from pel_core.inference.contracts import (
    InferenceError,
    StructuredRequest,
    StructuredResult,
    TextRequest,
    TextResult,
)
from pel_core.schemas.errors import ErrorCode

_LOOPBACK_BASE = re.compile(r"^http://127\.0\.0\.1:(\d{2,5})/v1$")
MAX_RESPONSE_BYTES = 256 * 1024
MAX_STREAM_EVENTS = 20_000
"""A streamed answer of at most 8192 tokens sends one event per token or fewer, plus usage."""


class OpenAICompatibleBackend:
    def __init__(
        self,
        *,
        base_url: str,
        served_model: str,
        extra_body: Mapping[str, Any] | None = None,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        match = _LOOPBACK_BASE.fullmatch(base_url)
        if match is None or not 1024 <= int(match.group(1)) <= 65535:
            raise ValueError("the planning backend must be http://127.0.0.1:<port>/v1")
        self._base_url = base_url
        self._served_model = served_model
        self._extra_body = dict(extra_body or {})
        self._transport = transport

    @property
    def model_id(self) -> str:
        return self._served_model

    def _extra_for(self, request: StructuredRequest | TextRequest) -> dict[str, Any]:
        """Thinking per task (final stabilization): the chat template's ``enable_thinking``
        follows the request whenever the server takes that switch (it is in the configured
        extra body) or the request asks for thinking."""
        body = dict(self._extra_body)
        kwargs = dict(body.get("chat_template_kwargs") or {})
        if "enable_thinking" in kwargs or request.thinking:
            kwargs["enable_thinking"] = request.thinking
            body["chat_template_kwargs"] = kwargs
        return body

    def generate_structured(self, request: StructuredRequest) -> StructuredResult:
        body: dict[str, Any] = {
            **self._extra_for(request),
            "model": self._served_model,
            "messages": [m.model_dump() for m in request.messages],
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "schema": request.output_schema,
                    "strict": True,
                },
            },
        }
        started = time.monotonic()
        try:
            with httpx2.Client(
                transport=self._transport, timeout=request.timeout_seconds, follow_redirects=False
            ) as http:
                response = http.post(f"{self._base_url}/chat/completions", json=body)
        except httpx2.TimeoutException:
            raise InferenceError(ErrorCode.TIMEOUT) from None
        except httpx2.HTTPError:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
        latency = time.monotonic() - started
        if response.status_code != 200 or len(response.content) > MAX_RESPONSE_BYTES:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY)
        try:
            payload = response.json()
            if not isinstance(payload, dict):
                raise TypeError("envelope is not an object")
            text = payload["choices"][0]["message"]["content"]
            usage = payload.get("usage")
            if not isinstance(usage, dict):
                usage = {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
        content: dict[str, Any] | None
        try:
            parsed = json.loads(text) if isinstance(text, str) else None
            content = parsed if isinstance(parsed, dict) else None
        except ValueError:
            content = None
        return StructuredResult(
            content=content,
            model_id=self._served_model,
            latency_seconds=latency,
            prompt_tokens=_count(usage.get("prompt_tokens")),
            completion_tokens=_count(usage.get("completion_tokens")),
        )

    def generate_text(self, request: TextRequest) -> TextResult:
        """Plain text, streamed (F2, ADR-0034), so the time to the first token is measured. The
        whole answer is collected before anything is returned: no partial output leaves."""
        body: dict[str, Any] = {
            **self._extra_for(request),
            "model": self._served_model,
            "messages": [m.model_dump() for m in request.messages],
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        started = time.monotonic()
        first: float | None = None
        parts: list[str] = []
        size = 0
        usage: dict[str, Any] = {}
        events = 0
        try:
            with (
                httpx2.Client(
                    transport=self._transport,
                    timeout=request.timeout_seconds,
                    follow_redirects=False,
                ) as http,
                http.stream("POST", f"{self._base_url}/chat/completions", json=body) as response,
            ):
                if response.status_code != 200:
                    raise InferenceError(ErrorCode.BACKEND_UNHEALTHY)
                for line in response.iter_lines():
                    if time.monotonic() - started > request.timeout_seconds:
                        raise InferenceError(ErrorCode.TIMEOUT)
                    size += len(line)
                    events += 1
                    if size > MAX_RESPONSE_BYTES * 4 or events > MAX_STREAM_EVENTS:
                        raise InferenceError(ErrorCode.BACKEND_UNHEALTHY)
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    piece, counts = _event(data)
                    if counts is not None:
                        usage = counts
                    if piece:
                        if first is None:
                            first = time.monotonic() - started
                        parts.append(piece)
        except httpx2.TimeoutException:
            raise InferenceError(ErrorCode.TIMEOUT) from None
        except httpx2.HTTPError:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
        text = "".join(parts)
        if len(text) > MAX_RESPONSE_BYTES:
            raise InferenceError(ErrorCode.BACKEND_UNHEALTHY)
        return TextResult(
            text=text,
            model_id=self._served_model,
            latency_seconds=time.monotonic() - started,
            first_token_seconds=first,
            prompt_tokens=_count(usage.get("prompt_tokens")),
            completion_tokens=_count(usage.get("completion_tokens")),
        )


def _event(data: str) -> tuple[str, dict[str, Any] | None]:
    """One streamed chunk: its content (reasoning is not answer text) and any usage block."""
    try:
        chunk = json.loads(data)
    except ValueError:
        raise InferenceError(ErrorCode.BACKEND_UNHEALTHY) from None
    if not isinstance(chunk, dict):
        raise InferenceError(ErrorCode.BACKEND_UNHEALTHY)
    usage = chunk.get("usage")
    piece = ""
    choices = chunk.get("choices")
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        delta = choices[0].get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("content"), str):
            piece = delta["content"]
    return piece, usage if isinstance(usage, dict) else None


def _count(value: object) -> int | None:
    """A token count, or None for anything that is not a non-negative integer."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None
