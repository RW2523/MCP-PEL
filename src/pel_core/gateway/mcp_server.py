"""The MCP face of the gateway: tools only, built on the pinned SDK's low-level server.

Facts this module relies on were observed against mcp==2.4.0 (ADR-0002):

- the SDK does not validate tool arguments against a tool's inputSchema, and it
  does not check a called tool against the listing, so both are enforced here;
- ``ctx.request`` is the per-message HTTP request, so identity is resolved per
  request and never inherited from a session;
- an exception escaping a handler is logged by the SDK with its message, so
  handlers here never raise.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import anyio
import mcp.types as types
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel import Server

from pel_core import __version__
from pel_core.errors import PelError
from pel_core.gateway.service import GatewayService, Payload
from pel_core.identity import IdentityResolver
from pel_core.schemas import (
    CapabilityDefinition,
    ErrorCode,
    SafeError,
    SideEffectClass,
    TrustedContext,
)

_logger = logging.getLogger("pel.gateway")

SERVER_NAME = "mcp-pel"
_INSTRUCTIONS = (
    "Private execution layer. Only the tools listed for you are available. "
    "Results are approved minimal outputs; individual records are never returned."
)


def _to_text(payload: Payload) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _success(payload: Payload) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(text=_to_text(payload))],
        structured_content=payload,
    )


def _failure(error: SafeError) -> types.CallToolResult:
    payload: Payload = error.model_dump(mode="json")
    return types.CallToolResult(
        content=[types.TextContent(text=_to_text(payload))],
        structured_content=payload,
        is_error=True,
    )


def _to_tool(definition: CapabilityDefinition) -> types.Tool:
    read_only = definition.side_effect is SideEffectClass.NONE
    return types.Tool(
        name=definition.name,
        description=definition.description,
        input_schema=dict(definition.input_schema),
        output_schema=dict(definition.output_schema),
        annotations=types.ToolAnnotations(
            read_only_hint=read_only,
            # Deletes and cancels remove or stop something; other writes only add (R07).
            destructive_hint=definition.destructive,
            # Reads change nothing; a repeated delete or cancel has no further effect.
            idempotent_hint=read_only or definition.destructive,
            # Only tools that use the egress gateway reach beyond the Spark (ADR-0027).
            open_world_hint=definition.open_world,
        ),
    )


def build_mcp_server(service: GatewayService, resolver: IdentityResolver) -> Server[Any]:
    def resolve(ctx: ServerRequestContext[Any]) -> TrustedContext | None:
        """Identity comes from the authenticated transport credential and nothing else."""
        user = getattr(ctx.request, "user", None)
        if not isinstance(user, AuthenticatedUser):
            return None
        return resolver.resolve(user.access_token)

    async def on_list_tools(
        ctx: ServerRequestContext[Any], params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        try:
            context = await anyio.to_thread.run_sync(resolve, ctx)
        except Exception as error:
            # Fail closed: an identity lookup that errors shows nothing.
            _logger.error("identity lookup failed: %s", type(error).__name__)
            context = None
        visible = await anyio.to_thread.run_sync(service.visible_capabilities, context)
        return types.ListToolsResult(tools=[_to_tool(definition) for definition in visible])

    async def on_call_tool(
        ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        try:
            context = await anyio.to_thread.run_sync(resolve, ctx)
            payload = await anyio.to_thread.run_sync(
                service.call, context, params.name, params.arguments
            )
            return _success(payload)
        except PelError as error:
            return _failure(error.to_safe_error())
        except Exception as error:
            _logger.error("handler failed: %s", type(error).__name__)
            return _failure(SafeError(code=ErrorCode.INTERNAL_ERROR))

    server: Server[Any] = Server(
        SERVER_NAME,
        version=__version__,
        instructions=_INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        # We use no Mcp-Param-* headers. Without this the SDK runs tools/list before
        # every tools/call to look for header declarations.
        get_tool_input_schema=lambda _name: None,
    )
    # No request telemetry leaves the gateway until it has been reviewed.
    server.middleware.clear()
    return server
