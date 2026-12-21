# Troubleshooting

Problems seen on the reference Spark, with what to check. Known upstream issues and their status
are in [references/KNOWN_ISSUES.md](references/KNOWN_ISSUES.md).

## The gateway or console will not start

It prints one line and exits with status 2. The line says why:

| Message | Meaning, and what to do |
|---|---|
| `invalid settings: unknown settings: PEL_…` | A `PEL_*` variable is misspelt or not supported. Remove it |
| `invalid settings: … PEL_STRICT_LOCAL=false is not supported` | There is no external fallback; leave it `true` |
| `refusing to start: the issuer publishes no usable signing key` | Keycloak is down or still starting. `make stack-status`; after a PostgreSQL restart Keycloak needs about 20 s |
| `cannot reach the vector store` | Qdrant is down, or its API key file is missing. `make stack-up` |
| `cannot enable agents: the OpenShell gateway is not running or not trusted` | `make openshell-verify`, then `make openshell-start` |
| `another gateway controls the applications on this Spark` | Only one gateway may run the model apps. Stop the other one |
| `invalid workflow template` / a policy error | A reviewed file does not validate. Revert it, or fix it and review it again |

## A tool call is refused

| Code | Usual cause |
|---|---|
| 401 on every request | Token expired (5 minutes), wrong audience, or the person, device or grant was revoked in the registry |
| `POLICY_DENIED` | No permit for this person and tool, or a write without the write permit, or an agent asking for data. Use the console's policy playground to see which check fails |
| `RELEASE_DENIED` | The group is under 10 people, the grant's budget is spent, the question would difference an earlier release, or the yes/no cap for that group is reached |
| `INVALID_SCHEMA` | An argument is missing, unknown or the wrong type. See [TOOL_REFERENCE.md](TOOL_REFERENCE.md) |
| `RESOURCE_QUEUED` | Too many unfinished jobs (8 per person, 32 per tenant), or the job is waiting for memory |
| `RESULT_EXPIRED` | Job results are erased after 24 hours |
| `INTERNAL_ERROR` | A defect on the server side: the audit log has the capability and error type, never the data. A result that does not match its declared schema is also withheld this way |
| HTTP 503 `{"error":"unavailable"}` | A backing service (usually PostgreSQL) is down. The gateway fails closed; it recovers once the service is back |

## A model app does not come up

The lifecycle answers `NotReady` with a reason, recorded in the console's status:

- `incompatible`: a reviewed file differs (model config hash, checkpoint SHA-256, template
  digest) or the profile is missing. The app is checked again at most once a minute.
- `backing_off`, then `failed`: the start failed repeatedly. A failed app gets one more start
  after 10 minutes. Check `docker logs mcp-pel-<app>` and free memory (`free -g`).
- `insufficient_resources`: not enough unified memory. Idle apps are stopped to make room; a busy
  one never is. Qwen4 on vLLM (~76 GiB) and on Ollama (~55 GiB) cannot both be loaded.
- The planner's first answer waits for vLLM's cold start (about 2 to 2.5 minutes).

## Containers and network

- Every MCP-PEL container has a dead DNS resolver and no outbound route. A model that tries to
  download something fails by design.
- `ss -ltn` should show MCP-PEL's ports on 127.0.0.1 only (8765, 8766, 54329, 18080, 6333, 11435,
  8000, 8188, 17670). `tools/demo.py` checks this and stops if one is not.
- OpenShell must stay at 0.1.12 until upstream publishes the Docker driver again.

## Getting evidence

- `make check-all`, `make spark-smoke`, `make test-browser`: tests.
- `make release-check`: generated documents, OpenShell install, backup and restore drill.
- `uv run pelctl verify-audit`: the whole audit chain.
- `make measure`: control-plane timings on this Spark.
