# Developer integration guide

Which door to use, what they share, and where the details are.

## Choose a way in

| You are building | Use | Sign-in | Details |
|---|---|---|---|
| An AI host or agent that speaks MCP | MCP at `/mcp` | OAuth with PKCE, registered device client, scope `mcp-pel` | [MCP_CLIENT_GUIDE.md](MCP_CLIENT_GUIDE.md), [TOOL_REFERENCE.md](TOOL_REFERENCE.md) |
| A desktop, phone or script application for a person | Application API at `/api/v1` (on the Spark only, for now) | OAuth with PKCE, owner-registered application, scope `pel-api` | [APPLICATION_API.md](APPLICATION_API.md), [OpenAPI](openapi/application-api-v1.json), [sample](../examples/application_client/README.md) |
| A new local model server or application behind MCP-PEL | Adapter SDK | – | [ADAPTER_SDK.md](ADAPTER_SDK.md), [integration checklist](references/APPLICATION_INTEGRATION_GUIDE.md) |
| A draft adapter from an application's own OpenAPI file | `tools/import_openapi.py` | – | [ADR-0042](ADR/0042-d1-openapi-importer.md) |
| Tools of another MCP server | MCP bridge (reviewed file, off by default) | – | [ADR-0043](ADR/0043-d1-mcp-bridge.md) |
| A multi-step task from existing tools | Workflow template in `workflows/` | – | [ADR-0015](ADR/0015-workflows.md) and the existing templates |

The workspace page has its own API ([WORKSPACE_API.md](WORKSPACE_API.md)). It is for that page only.

## What every door shares

One call path: identity from the registry → application scopes → Cedar policy → effect permit → handler or
durable job → release guard and ledger → output schema → audit. No door has a shorter way.

- **The person's permissions decide**, at every call. A token, a tool name or a model's plan grants nothing.
- **Closed schemas** both ways. Unknown input is refused; an output that does not match is withheld.
- **Errors are codes**: `policy_denied` covers "not allowed", "not yours" and "no such tool" alike.
- **Long work is a job** with a state, a deadline, cancellation and an idempotency key where declared.
- **A stored result is released again** each time it is read, so it can be withdrawn.
- **Contents of private files** never come back over MCP or the API, only in the managed viewer.

## Useful tools for integrators

| Tool | For |
|---|---|
| `preview_execution` | what a call would do and what could leave, without running it |
| `estimate_job_resources` | whether a job can run now |
| `generate_structured_output` | one JSON object in **your** JSON Schema, checked by code; `valid: false` when the model could not. A valid shape is not a true content |
| `verify_receipt` | checking a signed release receipt |

`generate_structured_output` accepts closed objects, arrays, scalars, `enum`, `const` and bounds. Example
arguments:

```json
{"prompt": "Synthetic: the blue crate holds 12 lamps.",
 "json_schema": "{\"type\":\"object\",\"required\":[\"lamps\"],\"properties\":{\"lamps\":{\"type\":\"integer\"}}}",
 "wait_seconds": 0}
```

## Adding a tool to MCP-PEL

1. Definition in `src/pel_core/registry/` (closed schemas, side effect, description of at most 300 characters).
2. Handler reached through `GatewayService`; a job also joins the places listed in
   [DEVELOPMENT_LEARNINGS.md](DEVELOPMENT_LEARNINGS.md) ("A new job capability").
3. A Cedar document in `policies/`; a tool that writes also needs `private_writes_v1`.
4. A scope name if it starts a new catalog group.
5. Tests: refused for the wrong person, wrong input, and the allowed case.
6. A row in `docs/capability_evidence.toml`, then regenerate:

   ```bash
   uv run python tools/tool_reference.py && uv run python tools/api_reference.py && uv run python tools/capability_inventory.py
   ```

`make docs` and the offline tests fail if a step was forgotten.

## Testing without private data or the GPU

- `make check` needs no services. `make stack-up && make test-services` needs PostgreSQL, Keycloak and Qdrant.
- Services tests replace the models with scripted ones. Say so when you report a result: the words for each
  kind of evidence are in [CAPABILITY_INVENTORY.md](CAPABILITY_INVENTORY.md).
- Only synthetic data and the synthetic people from `tools/keycloak_setup.py`.
