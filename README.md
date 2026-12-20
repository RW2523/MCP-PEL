# MCP-PEL

**Model Context Protocol — Private Execution Layer.** One MCP server on an NVIDIA DGX Spark that
lets an approved host (for example a Mac running an MCP client) use local models, data and tools,
while private data stays on the Spark unless a policy approves a specific, minimal result to leave.

MCP-PEL is a standard-MCP-compatible server, not a new protocol. It is a design being implemented
in phases. It has not been security reviewed and must not be used with real private data.

## Status

**Phase P0 complete: foundation only.** There is no server yet. What exists is the typed
contracts, fail-closed settings, a synthetic dataset, a read-only hardware preflight, and tests.
See [docs/STATUS.md](docs/STATUS.md) for exactly what is and is not verified, and
[docs/PHASE_PLAN.md](docs/PHASE_PLAN.md) for what comes next.

## Quick start

Needs [uv](https://docs.astral.sh/uv/) and GNU Make. Python 3.13 is used on the Spark.

```bash
make bootstrap   # create .venv from the lockfile
make check       # lint, type check, tests, secret scan
```

Other targets (`make help` lists them all):

| Target | What it does |
|---|---|
| `make test` | All tests that need no services or hardware |
| `make test-contracts` | Contract tests for the shared schemas |
| `make test-security` | Repository-hygiene tests and the secret scan |
| `make spark-preflight` | Read-only inventory of the machine; changes nothing |
| `make fixtures-summary` | Cohort sizes and digest of the synthetic dataset |

## Layout

```text
src/pel_core/
  settings.py     process settings; test shortcuts cannot load in real mode
  schemas/        typed contracts: identity context, policy decision, release, errors, capability
  synthetic/      invented finance dataset with canary markers, for tests and demos
  preflight.py    read-only hardware and software inventory
tests/            unit, contract and security tests
docs/             blueprint, phase plan, status matrix, ADRs
```

## Rules of the project

- Default deny. Identity and permissions come from the server, never from the request.
- Only typed, registered capabilities. No shell, Docker socket, free SQL or file paths.
- Synthetic data only until the security gates in the phase plan pass.
- Nothing is called supported until it has passed on real hardware.

The full set is in [CLAUDE.md](CLAUDE.md) and the
[blueprint](docs/IMPLEMENTATION_BLUEPRINT.md).

## Licence

Apache-2.0. See [LICENSE](LICENSE). Not affiliated with or endorsed by NVIDIA or Anthropic.
