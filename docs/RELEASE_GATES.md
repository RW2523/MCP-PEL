# Release gates (blueprint section 24; updated after stabilization, 2026-12-21)

The blueprint's suggested hardening gates, each with the evidence on this Spark or the reason it
is not met. "Met" means an automated or recorded run, not a design intention. These are release
goals; meeting them is evidence, not proof, and does not replace an independent review.

| Gate | State | Evidence |
|---|---|---|
| Every deterministic unauthorized-action and egress test denies | **met** | `make check` and `make test-services` (988 + 272 after stabilization, 2026-12-21); families mapped in `docs/SECURITY_TESTS.md` |
| Authorization tests include direct invocation and negative cases | **met** | hidden-tool, direct-API, wrong-role and no-CSRF tests at MCP, console, viewer and browser level |
| No critical unresolved vulnerability in scope | **met for dependencies; images not scanned** | OSV (owner-approved, names and versions only) on 2026-12-21: 58 Python and 74 npm pinned packages, 0 advisories (`docs/VULNERABILITY_SCAN.md`; a known-vulnerable control returned 18). Container images were not scanned (a scanner download was not approved). Code-level findings: `docs/MVP_REMEDIATION_PLAN.md`, all fixed except the owner items |
| Approved output and artifact reads re-authorized | **met** | every job result, release and artifact read re-checks identity and policy (`tests/services/test_p3_job_tools.py`, `test_p8_viewer.py`) |
| Concurrency and failure tests pass | **met** | ledger, lifecycle and scheduler concurrency tests; failure drills for PostgreSQL, OpenShell and Keycloak (`tests/services/test_p9_drills.py`, 3/3) |
| Dependency and secret scans completed | **met, except images** | secret scan clean; OSV dependency scan clean (`tools/vuln_scan.py`); SBOM and licences drift-checked; container image scan not run |
| Real hardware smoke tests for every integration labelled verified | **met** | `make spark-smoke`, 24/24 on 2026-12-21 after stabilization (Ollama, vLLM planner, ComfyUI, Qdrant documents, OpenShell, agents, workflows, drills). Qwen3.6 is labelled proposed, not verified, so it is outside this gate |
| Explicit documented limits and reproducible setup | **met** | `docs/LIMITATIONS.md`, `docs/INSTALL.md`, `docs/COMPATIBILITY.md`, `THREAT_MODEL.md` |
| No invented metrics | **met** | every number in `docs/BENCHMARKS.md` and the console is measured, with its date |
| Encrypted backup restores | **met** | `make release-check` (backup round trip): PASSED on 2026-12-21, schema 0013; a tampered file or another key is refused |
| Encryption at rest | **not met on this Spark** | plain ext4 root filesystem; only backups are encrypted (R37). Required before sensitive data |
| Independent security review, adversarial testing, legal and compliance assessment | **not done** | required by the blueprint before any sensitive use; outside what this project can do for itself |

## Release demonstration

`docs/DEMO_2026-12-21.md` is the recorded run of the blueprint's steps 1-5. A program played the
MCP host; a real Mac host is not yet part of it (A12, P2.8).
