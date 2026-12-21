# MCP-PEL

**Model Context Protocol — Private Execution Layer.** One standard MCP server on an NVIDIA DGX Spark
that lets an approved host (for example a Mac running an MCP client) use local models, data and
applications, while private data stays on the Spark. Only a specific, minimal result that a policy
approves may leave, with a signed receipt.

MCP-PEL is a standard MCP server, not a new protocol. It has not been independently security
reviewed and must not be used with real private data yet. See
[docs/LIMITATIONS.md](docs/LIMITATIONS.md).

## What it does

| Capability | What happens on the Spark |
|---|---|
| `compute_privately`, `compare_privately` | An aggregate or a yes/no over private records, released only above a group-size floor, within a budget, with a signed receipt |
| `ask` | The local Qwen4 planner turns a plain question into typed steps; each step is authorized, released and receipted like a direct call; numbers in the answer must trace to released values |
| `generate_text`, `analyze_image` | Qwen4 on MCP-PEL's own Ollama; vision over your own private images |
| `index_document`, `search_documents`, `answer_from_documents` | Private document search (Qdrant and local embeddings) with checked citations |
| `generate_image` | ComfyUI from one reviewed template; the image stays a private artifact |
| `run_workflow` | Reviewed multi-step workflows; every step authorized; approvals bound to the exact plan |
| `run_agent` | A bounded agent whose every tool call is authorized for you, with its calculations in an NVIDIA OpenShell sandbox with no network |
| `store_artifact`, `list_artifacts`, `delete_artifact` | Private files; hosts get handles and metadata only, and you see the content in the managed viewer |

Around them:
- an operator console (status, jobs, approvals, audit, policy playground, people and devices with
  revocation) in a separate process
  with admin authority only;
- a managed viewer where you, and only you, see your files;
- encrypted backups with a restore drill;
- an SBOM and a licence report.

## Status

Phases P0 to P9 are built and tested on the reference Spark, and a stabilization pass has fixed
the findings of a full code audit. It is a working **local MVP over synthetic data**, not yet an
open-source release and not ready for sensitive data: a real Mac host has not been tested, an
independent security review has not been done, and the open items are listed in the acceptance
report. Every component is labelled by what was actually verified on this Spark:

- [docs/MVP_ACCEPTANCE_REPORT.md](docs/MVP_ACCEPTANCE_REPORT.md): what is done, verified, open;
- [docs/STATUS.md](docs/STATUS.md): evidence and adapter labels;
- [docs/SECURITY_TESTS.md](docs/SECURITY_TESTS.md): the security tests against the blueprint's
  ten families;
- [docs/BENCHMARKS.md](docs/BENCHMARKS.md): measured numbers, including where MCP-PEL is slower
  or refuses.

## Install

[docs/INSTALL.md](docs/INSTALL.md) covers the Spark and the Mac.
[docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) lists what has been run. Also:
[architecture](docs/ARCHITECTURE.md), [configuration](docs/CONFIGURATION.md),
[connecting an MCP host](docs/MCP_CLIENT_GUIDE.md), [tool reference](docs/TOOL_REFERENCE.md),
[troubleshooting](docs/TROUBLESHOOTING.md), [backup and recovery](docs/BACKUP_AND_RECOVERY.md),
[limitations](docs/LIMITATIONS.md), [threat model](THREAT_MODEL.md),
[contributing](CONTRIBUTING.md), [changelog](CHANGELOG.md).

```bash
make bootstrap && make check      # environment, lint, types, offline tests, secret scan
make stack-up && make test-services
```

## Layout

```text
src/pel_core/
  gateway/     MCP server, request pipeline, job and tool handlers, real-mode wiring
  identity/    tokens, issuer keys, registry-resolved identity
  policy/      Cedar policies over policies/*.toml; the loader refuses unsafe ones
  guard/ ledger/ receipts/ audit/   release guard, disclosure ledger, signatures, hash chain
  jobs/        durable jobs, execution grants, workers, the ask job
  adapters/    Ollama, vLLM, ComfyUI, lifecycle and reservations
  planner/ inference/   model-agnostic planning, validation, grounding
  workflows/   templates, the engine, shared step authorization
  agents/      reviewed profiles, the agent loop, the OpenShell sandbox
  console/ viewer/ web/   operator console, managed viewer, sign-in and sessions
  sandbox/     the confined executor for in-process jobs
console/       React and TypeScript pages and browser tests
deploy/        compose stack, hardened model profiles, OpenShell config, locks
tools/         setup, backup and drill, SBOM, harnesses
tests/         unit, contract, integration, security, services, spark (device)
docs/          blueprint, plan, ADRs, status, security tests, guides
```

## Rules of the project

- Default deny. Identity and permissions come from the server, never from the request or a model.
- Only typed, registered capabilities. No shell, Docker socket, free SQL or file paths.
- No external model fallback while strict-local mode is on.
- Nothing is called supported until it has passed on real hardware.

The full set is in [CLAUDE.md](CLAUDE.md), the [blueprint](docs/IMPLEMENTATION_BLUEPRINT.md) and
[THREAT_MODEL.md](THREAT_MODEL.md). To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE) and [docs/LICENSES.md](docs/LICENSES.md) for dependencies. Not
affiliated with or endorsed by NVIDIA or Anthropic.
