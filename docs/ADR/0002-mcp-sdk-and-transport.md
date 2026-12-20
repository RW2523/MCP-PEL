# ADR-0002: MCP SDK, protocol revision and transport

Status: Accepted (P0 pin; P1 server API, transport and protocol revisions)

## Context

The blueprint requires the official, pinned Python MCP SDK and warns against assuming its API.
Everything below was read from the installed package or observed by running it on the DGX Spark
on 2026-12-20. Nothing is taken from memory of older SDK versions.

| Fact | Value |
|---|---|
| Package | `mcp==2.4.0` (also installs `mcp-types==2.4.0`) |
| `mcp.types.LATEST_PROTOCOL_VERSION` | `2026-07-28` |
| `mcp.types.DEFAULT_NEGOTIATED_VERSION` | `2025-03-26` |
| Negotiated by the SDK's own client, `mode="auto"` | `2026-07-28` |
| Negotiated by the SDK's own client, `mode="legacy"` | `2025-11-25` |
| Pulled in transitively | `starlette`, `uvicorn`, `pyjwt[crypto]`, `jsonschema`, `opentelemetry-api` |

## Decision

- Pin `mcp==2.4.0` exactly. `starlette` and `uvicorn` are imported directly, so they are pinned as
  direct dependencies too.
- **Server API: the SDK's low-level `Server`**, with only `on_list_tools` and `on_call_tool`
  registered. The higher-level decorator API registers tools globally and validates on our behalf;
  we need per-caller listings and our own validation order.
- **Transport: Streamable HTTP, stateless, whole-response JSON** (`stateless_http=True`,
  `json_response=True`). Stateless means every request carries its own credential and is
  authorized on its own; nothing is inherited from a session. JSON responses mean nothing is
  streamed, so no partial output can precede the release check.
- **Bind address: `127.0.0.1`, a constant.** It is not a setting in this phase. A remote host
  reaches the gateway through an SSH port-forward until ADR-0003 is decided.
- **Protocol revisions: whatever the pinned SDK negotiates.** Both the modern and the legacy
  handshake are tested end to end. The gateway's authorization does not depend on the revision,
  because identity comes from the HTTP credential on each request.
- **Tools only.** Resources, prompts, completion, logging, sampling and subscriptions have no
  handler and answer `Method not found`. The advertised capabilities are `{"tools"}`.
- The SDK's default OpenTelemetry middleware is removed. No request telemetry leaves the gateway
  until it has been reviewed.
- Long-running work will use explicit `get_job_status` / `cancel_job` / `get_job_result` tools
  rather than protocol task extensions that hosts may not support (P3).

## SDK behaviour the gateway must not rely on

Each of these was observed and has a test that fails if our own control is removed.

| Observed in `mcp==2.4.0` | What the gateway does about it |
|---|---|
| Tool arguments are **not** validated against the tool's `inputSchema` by the server | The gateway parses arguments into a closed, non-coercing model itself |
| A `tools/call` for a name absent from the caller's listing still reaches the handler | The gateway checks the registry and policy on every call |
| `tools/call` is served without a prior `initialize` in stateless mode | Nothing depends on the handshake; every request is authenticated |
| An exception escaping a handler is logged by the SDK **with its message** | Handlers never raise; failures become `INTERNAL_ERROR` and only the exception type is logged |
| On the modern protocol the SDK calls `tools/list` around each `tools/call` unless `get_tool_input_schema` is supplied | A `get_tool_input_schema` that returns `None` is supplied; no header-mapped parameters are used |
| Bearer auth is installed only when both `auth` and `token_verifier` are passed | Both are always passed; a test fails if the app is built without them |

Behaviour we do rely on, and test: with a loopback `host` the SDK enables Host and Origin
validation (421 for a foreign `Host`, 403 for a foreign `Origin`); a request without a valid
bearer token gets HTTP 401 before any MCP processing; bodies above the configured limit get 413.

## Consequences

Upgrading the SDK is a deliberate change: bump the pin, re-read the changelog, re-check the table
above, rerun `tests/integration`, and update this record. The SDK's `AuthSettings` requires an
issuer URL; until ADR-0004 is decided it is the reserved name `http://issuer.invalid` and no OAuth
metadata route is published.
