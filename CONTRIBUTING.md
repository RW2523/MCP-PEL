# Contributing to MCP-PEL

MCP-PEL protects private data, so changes are held to the security invariants in
[CLAUDE.md](CLAUDE.md) and the specification in
[docs/IMPLEMENTATION_BLUEPRINT.md](docs/IMPLEMENTATION_BLUEPRINT.md). Read both first.

## Ground rules

- **Never weaken a control to make something work.** Fail closed, or ask for a narrow approval.
- **Synthetic data only** in code, tests, fixtures and examples. No real names, records or
  credentials, ever. The secret scan (`make secrets-scan`) runs in CI.
- **No new capability without a type.** A tool is a `CapabilityDefinition` with closed input and
  output schemas, a side-effect class, `destructive` if it deletes or stops something, and a
  policy that permits it. A write needs a write (effect) permit too (ADR-0019).
- **No new dependency or download without review.** Python packages are pinned in `uv.lock`;
  container images and models are pinned by digest or SHA-256 in `deploy/`; npm packages in
  `console/package-lock.json`, installed with `--ignore-scripts`.
- **Label what you claim**: proposed, mock-tested, device-verified, unsupported or deferred. Never
  call something verified from a mock or a vendor document alone.

## Before a pull request

```bash
make check          # lint, strict types, offline tests, secret scan (what CI runs)
make check-all      # plus the tests against PostgreSQL, Keycloak and Qdrant (make stack-up)
make docs           # generated documents still match the code
```

On a DGX Spark, for anything that touches a model app or a container: `make spark-smoke`.

Every fix comes with a regression test that fails without it. Every security-relevant change
updates [docs/SECURITY_TESTS.md](docs/SECURITY_TESTS.md) and, if it changes a decision, an ADR.

## Adding an application adapter

Follow [docs/references/APPLICATION_INTEGRATION_GUIDE.md](docs/references/APPLICATION_INTEGRATION_GUIDE.md):
read the official playbook first, write a reviewed profile and manifest, pass the shared adapter
contract suite (`tests/contract`), and add a device smoke test before calling it device-verified.
`tests/unit/test_profile_hardening.py` and `tests/unit/test_stabilization_manifests.py` check every
profile and manifest automatically.

## Reporting a vulnerability

See [SECURITY.md](SECURITY.md). Do not open a public issue for a vulnerability.
