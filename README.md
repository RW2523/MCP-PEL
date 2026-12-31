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
| `start_vision_session`, `update_vision_session`, `get_vision_observations`, `stop_vision_session` | Live vision: your camera, from your own signed-in viewer, to the local VLM; frames are never stored |
| `schedule_task`, `extract_presentation`, `apply_code_change` | Schedules that run ordinary jobs under the grant they were made with; presentation review; a locked-down coder agent whose change applies only as a local branch after an approval of its exact diff |
| `read_news_feeds`, `send_agent_notification`, `propose_meeting_times` | Off by default. The only outbound traffic: five approved news feeds, Telegram to the owner's own chat (public or fixed text only), and a read-only calendar link, all through one allowlisted, audited egress gateway |
| `build_knowledge_graph`, `query_knowledge_graph`, `answer_from_graph`, `export_knowledge_graph` | Facts from your documents, each with the sentence that states it; contradictions pointed out; answers cited |
| `generate_structured_output` | Text into one JSON object in your own schema, checked by code |
| `generate_video` | Short local videos (Wan 2.2) at 832x480 |
| `transcribe_audio`, `generate_audio` | Recordings written down and text spoken, by local models on the processor |
| `start_voice_session`, `stop_voice_session` | Talk in a workspace conversation: your words become an ordinary message, answers are read aloud, no sound is kept |
| `estimate_job_resources` | A measured, rounded forecast of whether a job can run now; it never admits anything |

81 tools in all: the [capability inventory](docs/CAPABILITY_INVENTORY.md) lists each with the evidence for it
(mock, service, browser or hardware), and the [tool reference](docs/TOOL_REFERENCE.md) what it takes and returns.
One is a test tool that is off in production.

Around them:
- an operator console (status, jobs, approvals, audit, policy playground, people and devices with
  revocation, system and orchestration views, a read-only catalog, and severe-violation alerts) in
  a separate process with admin authority only, plus Prometheus and Grafana on loopback;
- a managed viewer where you, and only you, see your files, and where an HR administrator with an
  HR case grant sees HR records (never over MCP);
- every model, document and image step in its own confined process with hard limits;
- an optional K3s mode, locked down, beside the default Docker mode;
- a private workspace for browsers and phones ([user guide](docs/WORKSPACE_USER_GUIDE.md)) and an application API
  with a sample client ([guide](docs/APPLICATION_API.md)), both on the same call path;
- encrypted backups with a restore drill;
- an SBOM and a licence report.

## Status

Phases P0 to P9 and the extended phases E1 to E7 are built and tested on the reference Spark,
with a final stabilization pass. The MVP was tagged `v0.1.0` after a real Mac host (Claude Code
over Tailscale) passed. It is **not ready for sensitive data**: disk encryption and an independent
security review are still required, and the data so far is synthetic. Every component is labelled
by what was actually verified on this Spark:

- [docs/FINAL_ACCEPTANCE_CHECKLIST.md](docs/FINAL_ACCEPTANCE_CHECKLIST.md): everything still open before a stable release;
- [docs/STAGE2_ACCEPTANCE_REPORT.md](docs/STAGE2_ACCEPTANCE_REPORT.md): the current state;
- [docs/EXTENDED_ACCEPTANCE_REPORT.md](docs/EXTENDED_ACCEPTANCE_REPORT.md): the state at `v0.2.0`;
- [docs/MVP_ACCEPTANCE_REPORT.md](docs/MVP_ACCEPTANCE_REPORT.md): the MVP baseline;
- [docs/STATUS.md](docs/STATUS.md): evidence and adapter labels;
- [docs/SECURITY_TESTS.md](docs/SECURITY_TESTS.md): the security tests against the blueprint's
  ten families;
- [docs/BENCHMARKS.md](docs/BENCHMARKS.md): measured numbers, including where MCP-PEL is slower
  or refuses.

## Install

[docs/INSTALL.md](docs/INSTALL.md) covers the Spark and the Mac.
[docs/COMPATIBILITY.md](docs/COMPATIBILITY.md) lists what has been run. Also:
[architecture](docs/ARCHITECTURE.md), [configuration](docs/CONFIGURATION.md),
[connecting a Mac or a phone](docs/CONNECTING.md), [MCP hosts](docs/MCP_CLIENT_GUIDE.md),
[developers](docs/DEVELOPER_GUIDE.md), [tool reference](docs/TOOL_REFERENCE.md),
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
  sandbox/     confined executors: one per model, document or image step, and agent compute
  egress/ orchestration/ system/ incidents.py catalog.py hr.py
               egress gateway, Docker or K3s placement, telemetry, severe violations, catalog,
               the HR managed view
console/       React and TypeScript pages and browser tests
deploy/        compose stack, hardened model profiles, OpenShell config, locks
tools/         setup, backup and drill, SBOM, harnesses
tests/         unit, contract, integration, security, services, spark (device)
docs/          blueprint, plan, ADRs, status, security tests, guides
```

## Rules of the project

- Default deny. Identity and permissions come from the server, never from the request or a model.
- Only typed, registered capabilities. No shell, Docker socket, free SQL or file paths.
- No external model fallback while strict-local mode is on; nothing leaves except through the
  egress gateway, which is off by default.
- Nothing is called supported until it has passed on real hardware.

The full set is in [CLAUDE.md](CLAUDE.md), the [blueprint](docs/IMPLEMENTATION_BLUEPRINT.md) and
[THREAT_MODEL.md](THREAT_MODEL.md). To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE) and [docs/LICENSES.md](docs/LICENSES.md) for dependencies. Not
affiliated with or endorsed by NVIDIA or Anthropic.
