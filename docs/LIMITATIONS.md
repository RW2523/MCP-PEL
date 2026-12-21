# Known limitations (P9, 2026-12-21)

What MCP-PEL does not do, or does not yet prove. The threat model's own limits are in
[THREAT_MODEL.md](../THREAT_MODEL.md); open test cases are in
[SECURITY_TESTS.md](SECURITY_TESTS.md); operational problems are in
[references/KNOWN_ISSUES.md](references/KNOWN_ISSUES.md).

## Not yet done

- **No real MCP host has been tested.** Only the official SDK client and raw HTTP. The manual
  Mac test (A12) and the Tailscale HTTPS switch-on (P2.8) wait on the owner.
- **No independent security review.** The blueprint requires one before any sensitive use.
- **Synthetic data only.** Nothing has been run on real private data, by design.
- **Not built:** training and quantization (skipped by the owner), the knowledge graph (txt2kg,
  deferred), video, TensorRT-LLM, NVFP4 model variants (step C not approved), GUI automation
  (NOCA).

## By design

- **Disclosure control is heuristic.** Minimum group sizes, budgets, differencing checks and
  per-cohort caps reduce re-identification; they are not differential privacy.
- **Free-form model text cannot be proven leak-free.** MCP-PEL checks that numbers trace to
  released values and citations to retrieved passages, but text can still paraphrase.
  High-assurance answers use fixed forms (aggregates, yes/no).
- **Once released, data is gone.** Revocation stops future access only, and a generic MCP host
  may forward anything it receives to its own model.
- **Local means plaintext in memory on the Spark.** No confidential computing or encrypted
  compute.
- **One gateway per Spark.** A second gateway would contest the applications.
- **Sessions live in memory.** Restarting the console or the gateway signs everyone out.

## Measured limits on this Spark

- **The planner's first answer waits for its cold start.** vLLM needs about 2 to 2.5 minutes
  before the first answer; warm turns take seconds.
- **The two large models compete for memory.** Qwen4 on Ollama (about 55 GiB) and on vLLM (about
  76 GiB) cannot both be loaded; reservations make them take turns.
- **An agent's computation costs about 1.5 s.** Each one creates and deletes its own sandbox.
- **No vision on the planner.** Qwen4's vision encoder needs driver R595 or later; the planner
  runs text-only. Vision runs through Ollama.

## Dependencies to watch

- **OpenShell is pinned to 0.1.12**, because 0.1.13 has no Docker driver. Move up once upstream
  publishes it again, after re-running the device tests.
- **The Qwen3.6 fallback profile is not hardened.** Harden it before any use.
- **cedarpy's licence is not stated in its metadata.** Verify it upstream before a release.
- **`get_job_result` declares only some result shapes.** A strict client may reject a workflow or
  document result.
