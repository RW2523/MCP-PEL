# MCP-PEL

**Model Context Protocol — Private Execution Layer.** One MCP server on an NVIDIA DGX Spark that
lets an approved host (for example a Mac running an MCP client) use local models, data and tools,
while private data stays on the Spark unless a policy approves a specific, minimal result to leave.

MCP-PEL is a standard-MCP-compatible server, not a new protocol. It is a design being implemented
in phases. It has not been security reviewed and must not be used with real private data.

## Status

**Phase P1 complete except the manual Mac test.** There is a working MCP server, but it is a
test-mode slice: it serves one aggregate over an invented dataset, with a stand-in for identity,
on the loopback address only. An authorized analyst gets one number; everything else is denied.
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
| `make test-security` | Security tests and the secret scan |
| `make test-acceptance` | The P1 allow/deny acceptance tests, including real HTTP and a separate process |
| `make run-dev` | Start the test-mode gateway on `127.0.0.1:8765` with synthetic data |
| `make spark-preflight` | Read-only inventory of the machine; changes nothing |
| `make fixtures-summary` | Cohort sizes and digest of the synthetic dataset |

## Try the P1 slice

```bash
make run-dev
```

The gateway prints its address and the path of an owner-only file holding throwaway tokens for
the synthetic principals. Point an MCP client at `http://127.0.0.1:8765/mcp` with the header
`Authorization: Bearer <token>`. To reach it from a Mac, see
[docs/P1_MAC_TEST.md](docs/P1_MAC_TEST.md). It refuses to start in real mode.

## Layout

```text
src/pel_core/
  settings.py     process settings; test shortcuts cannot load in real mode
  schemas/        typed contracts: identity context, policy decision, release, errors, capability
  identity/       resolves a credential to a server-held identity (test-mode stand-in in P1)
  policy/         default-deny decisions behind five separate checks
  registry/       the closed set of capabilities and their schemas
  runtime/        the one private computation: a fixed aggregate over synthetic data (mock)
  guard/          input guard and release guard
  audit/          metadata-only decision log
  gateway/        control loop, MCP server, HTTP app, test-mode entry point
  synthetic/      invented finance dataset with canary markers, for tests and demos
  preflight.py    read-only hardware and software inventory
tests/            unit, contract, integration (real HTTP) and security tests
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
