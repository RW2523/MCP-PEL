# Connecting an MCP host to MCP-PEL

Status: tested with the official MCP Python SDK client (`mcp==2.4.0`, protocol versions 2026-07-28 and
2025-11-25) over loopback HTTP, and with **Claude Code on a real Mac** over Tailscale (2026-12-21 and
2026-12-23; the repeat after the later security changes is still open). Step by step:
[CONNECTING.md](CONNECTING.md).

## The endpoint

| | Loopback (on the Spark) | Tailnet (after P2.8) |
|---|---|---|
| MCP | `http://127.0.0.1:8765/mcp` | `https://<spark>.<tailnet>.ts.net/mcp` |
| Protected-resource metadata | `/.well-known/oauth-protected-resource/mcp` | same path on the tailnet name |
| Transport | Streamable HTTP, stateless, whole JSON responses | same, over Tailscale's TLS |

The gateway listens on 127.0.0.1 only. Tailscale `serve` forwards `/mcp`, the metadata path, `/viewer`,
`/workspace` and Keycloak's sign-in paths, nothing else, and never uses `funnel`.

## Signing in

The host discovers Keycloak from the metadata and signs in with the authorization code flow and
PKCE, using the pre-registered public client `pel-device-mac-1` (redirect to `http://127.0.0.1/*`
or `http://localhost/*`). Dynamic client registration is off, so the host must let you type a
client ID. Tokens last 5 minutes, carry the gateway's audience and the `mcp-pel` scope, and are
checked on every request against MCP-PEL's own registry (person, tenant, device, grant). A token
alone is never a permission.

Only synthetic users exist (for example `analyst-a`). Their passwords are in the owner-only file
`~/.config/mcp-pel/secrets/dev-identities.json` on the Spark.

## What the host sees

- **Tool discovery is personal.** `tools/list` shows only the tools this person may run and, for
  writes, may also write (ADR-0019). A hidden tool and a missing one look the same.
- **Every tool is typed.** Closed input and output schemas; unknown fields are refused. Every
  result is checked against its output schema before it leaves; anything else is withheld.
  The full list, with what each tool returns and which policy permits it, is in
  [TOOL_REFERENCE.md](TOOL_REFERENCE.md).
- **Annotations are honest.** Reads say `readOnlyHint`; deletes and `cancel_job` say
  `destructiveHint`; only the egress tools and those that can run them say `openWorldHint: true` (egress is off
  by default).
- **Errors are fixed codes.** `POLICY_DENIED`, `RELEASE_DENIED`, `INVALID_SCHEMA`,
  `RESOURCE_QUEUED`, `RESULT_EXPIRED` and so on, each with a fixed message. They never carry
  data, paths or stack traces.
- **Only tools.** Resources, prompts, sampling and logging answer "method not found".

## Long-running work

Model-backed tools (`generate_text`, `analyze_image`, `ask`, `generate_image`, document tools,
`run_workflow`, `run_agent`) are jobs. Each call accepts `wait_seconds`: if the job finishes in
time the result comes back at once; otherwise the host gets a `job_id` and polls
`get_job_status`, then `get_job_result`. `cancel_job` stops a job. A model's first start can
take about two minutes (see [BENCHMARKS.md](BENCHMARKS.md)).

## What leaves the Spark, and what does not

Anything an MCP host receives may be forwarded to the host's own model and its cloud. So:

- private data leaves only as an approved release (an aggregate, a yes/no, a cited excerpt of a
  document you may read), each with a signed receipt where applicable;
- generated images and stored files leave only as handles (an `artifact_id`); their content is
  shown only in the managed viewer (`/viewer`), to their owner, in a browser, never to the host;
- raw records, prompts, embeddings and intermediate values never leave.

## Checking that it works (A12)

Follow the table in [P1_MAC_TEST.md](P1_MAC_TEST.md) section 4 and record the host's name and version. Claude
Code is the only desktop host checked so far.
