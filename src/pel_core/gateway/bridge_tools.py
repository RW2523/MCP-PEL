"""Bridged MCP tools (D1, ADR-0043): one handler per reviewed downstream tool.

Each call is authorized by the gateway's one call path like any tool (Cedar, effect permit,
discovery), so a bridged tool nobody is permitted stays invisible. The handler checks the
arguments against MCP-PEL's own closed schema, runs the reviewed server in a confined step with
no network (``pel_core.sandbox.bridge_step``) and checks the structured result against MCP-PEL's
own output schema; the gateway checks it once more before it leaves. Bridged calls are short and
synchronous, bounded by the file's timeout: no queue, no retry.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from pydantic import JsonValue

from pel_core.bridge.config import BridgedTool, BridgeServer
from pel_core.errors import PelError
from pel_core.incidents import Kind
from pel_core.schemas import CapabilityDefinition, ErrorCode, ReasonCode, TrustedContext

Payload = dict[str, JsonValue]
MAX_ARGUMENT_BYTES = 64 * 1024
BRIDGE_TASKS = 64
"""Processes and threads for the step and the server it starts (the cgroup caps the tree)."""


class BridgeTools:
    def __init__(
        self,
        servers: Mapping[str, BridgeServer],
        work_root: Path,
        record_incident: Callable[[Kind, str, str], object] | None = None,
        runner: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        from pel_core.sandbox.runner import run_confined

        self._tools: dict[str, tuple[BridgeServer, BridgedTool]] = {
            tool.name: (server, tool) for server in servers.values() for tool in server.tools
        }
        self._work_root = work_root
        self._record = record_incident or (lambda kind, reason, capability: None)
        self._run = runner or run_confined

    def capabilities(self) -> tuple[CapabilityDefinition, ...]:
        return tuple(tool.capability() for _, tool in self._tools.values())

    def handlers(self) -> dict[str, Callable[[TrustedContext, Any], Payload]]:
        return {name: self._handler(name) for name in self._tools}

    def _handler(self, name: str) -> Callable[[TrustedContext, Any], Payload]:
        def call(ctx: TrustedContext, arguments: Any) -> Payload:
            return self.call(ctx, name, arguments)

        return call

    def call(self, ctx: TrustedContext, name: str, arguments: Any) -> Payload:
        import json

        from pel_core.sandbox.runner import SandboxFailed
        from pel_core.sandbox.scope import user_scopes_available

        server, tool = self._tools[name]
        if (not isinstance(arguments, dict)
                or len(json.dumps(arguments)) > MAX_ARGUMENT_BYTES
                or not Draft202012Validator(tool.input_schema).is_valid(arguments)):  # fmt: skip
            raise PelError(ErrorCode.INVALID_SCHEMA, ReasonCode.INVALID_INPUT)
        if not user_scopes_available():
            raise PelError(ErrorCode.BACKEND_UNHEALTHY, ReasonCode.STEP_FAILED)
        self._work_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            result = self._run(
                ["pel_core.sandbox.bridge_step"],
                {"module": server.module, "remote": tool.remote, "digest": tool.remote_digest,
                 "arguments": arguments, "timeout": server.timeout_seconds},
                work_root=self._work_root, memory_mib=server.memory_mib,
                cpu_seconds=server.timeout_seconds, max_tasks=BRIDGE_TASKS, cgroup=True,
                timeout_seconds=server.timeout_seconds + 10, should_cancel=lambda: False,
            )  # fmt: skip
        except SandboxFailed as failed:
            code = str(failed)
            if code == "bridge_tool_changed":
                # The reviewed definition no longer matches: possibly a changed or hostile server.
                self._record("bridge_tool_changed", code, name)
            elif code == "confinement_failed":
                self._record("confinement_failed", code, name)
            if code in ("bridge_timeout", "timeout"):
                raise PelError(ErrorCode.TIMEOUT, ReasonCode.STEP_FAILED) from None
            raise PelError(ErrorCode.BACKEND_UNHEALTHY, ReasonCode.STEP_FAILED) from None
        if not Draft202012Validator(tool.output_schema).is_valid(result):
            self._record("output_schema_violation", "bridge_output", name)
            raise PelError(ErrorCode.RELEASE_DENIED, ReasonCode.OUTPUT_NOT_IN_CONTRACT)
        return result
