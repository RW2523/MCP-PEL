# Release gates (blueprint section 24; updated after the final remediation, 2026-12-24)

The blueprint's suggested hardening gates, each with the evidence on this Spark or the reason it
is not met. "Met" means an automated or recorded run, not a design intention. These are release
goals; meeting them is evidence, not proof, and does not replace an independent review.

| Gate | State | Evidence |
|---|---|---|
| Every deterministic unauthorized-action and egress test denies | **met** | `make check` and `make test-services` (1452 + 383 on `276ae08`, 2026-12-24); families mapped in `docs/SECURITY_TESTS.md` |
| Authorization tests include direct invocation and negative cases | **met** | hidden-tool, direct-API, wrong-role and no-CSRF tests at MCP, console, viewer and browser level |
| No critical unresolved vulnerability in scope | **partly met** | Dependencies: OSV clean (`docs/VULNERABILITY_SCAN.md`). Images: Trivy found criticals (`docs/IMAGE_SCAN.md`); none is reachable from outside the containers' locked-down setup, the planner image has no fix available yet, and six image pins wait for the owner's refresh approval (R58) |
| Approved output and artifact reads re-authorized | **met** | every job result, release and artifact read re-checks identity and policy; a stored result needs the live grant it was made under and every tool in it still permitted (ADR-0032; `tests/services/test_remediation_results.py`, `test_p3_job_tools.py`, `test_p8_viewer.py`) |
| Concurrency and failure tests pass | **met** | ledger, lifecycle and scheduler concurrency tests; failure drills for PostgreSQL, OpenShell and Keycloak (`tests/services/test_p9_drills.py`, 3/3) |
| Dependency and secret scans completed | **met** | secret scan clean; OSV dependency scan clean (`tools/vuln_scan.py`); Trivy image scan done (`tools/image_scan.py`, findings in R58); SBOM and licences drift-checked |
| Real hardware smoke tests for every integration labelled verified | **met** | `make spark-smoke` 72/72 on `276ae08` (2026-12-24), with every model, document and image step confined: Ollama, vLLM planner and the Qwen3.6 fallback, ComfyUI, Qdrant documents, OpenShell and the confined backend, agents, the coder, workflows, live vision, K3s mode, drills; `make k3s-verify` 11/11 |
| Explicit documented limits and reproducible setup | **met** | `docs/LIMITATIONS.md`, `docs/INSTALL.md`, `docs/COMPATIBILITY.md`, `THREAT_MODEL.md` |
| No invented metrics | **met** | every number in `docs/BENCHMARKS.md` and the console is measured, with its date |
| Encrypted backup restores | **met** | `make release-check` (backup round trip): PASSED on 2026-12-24, schema 0023; a tampered file or another key is refused |
| Encryption at rest | **not met on this Spark** | plain ext4 root filesystem; only backups are encrypted (R37). Required before sensitive data |
| Independent security review, adversarial testing, legal and compliance assessment | **not done** | required by the blueprint before any sensitive use; outside what this project can do for itself |

## Release demonstration

`docs/DEMO_2026-12-21.md` is the recorded run of the blueprint's steps 1-5, with a program as the
MCP host. The real Mac host test (A12, Claude Code over Tailscale HTTPS, P2.8) passed on
2026-12-21: `docs/MVP_ACCEPTANCE_REPORT.md` section 11.
