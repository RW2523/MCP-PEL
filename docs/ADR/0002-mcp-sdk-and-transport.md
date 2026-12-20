# ADR-0002: MCP SDK, protocol revision and transport

Status: SDK pin accepted (P0). Choice of server API within the SDK is open until P1.

## Context

The blueprint requires the official, pinned Python MCP SDK and warns against assuming its API.
Facts read from the package installed in this repository on 2026-12-20 (not from memory):

| Fact | Value |
|---|---|
| Package | `mcp==2.4.0` (also installs `mcp-types==2.4.0`) |
| `mcp.types.LATEST_PROTOCOL_VERSION` | `2026-07-28` |
| `mcp.types.DEFAULT_NEGOTIATED_VERSION` | `2025-03-26` |
| Server modules present | `streamable_http`, `streamable_http_manager`, `stdio`, `sse`, `auth`, `transport_security`, `lowlevel`, `mcpserver`, `fastmcp`, `elicitation`, `subscriptions` |
| Pulled in transitively | `starlette`, `uvicorn`, `pyjwt[crypto]` (so `cryptography`), `jsonschema`, `opentelemetry-api` |

Only the module list and constants were inspected. No server code was written or run in P0, so
nothing about the SDK's behaviour is verified yet.

## Decision

- Pin `mcp==2.4.0` exactly; a test fails if the installed version drifts from the pin.
- Remote transport is Streamable HTTP. A local stdio bridge on the Mac is added only if the chosen
  MCP host cannot speak authenticated remote HTTP.
- Expose tools only. Resources, prompts, sampling, elicitation, subscriptions and log
  notifications stay disabled until each is mediated like a tool.
- Long-running work uses explicit `get_job_status` / `cancel_job` / `get_job_result` tools rather
  than newer protocol task extensions that hosts may not support.

## Open, to settle at the start of P1 by reading the SDK documentation

- Which server API to build on. The gateway must filter `tools/list` per caller and answer a
  hidden tool exactly like a non-existent one, so the lower-level server API is the likely choice.
- Which protocol revisions to accept. The SDK's default negotiated version is older than its
  latest; the authorization rules we rely on must exist in every revision we accept.
- How `transport_security` (host/origin validation) is configured for a tailnet address.

## Consequences

Upgrading the SDK is a deliberate change: bump the pin, re-read the changelog, rerun the
end-to-end MCP tests, and update this record.
