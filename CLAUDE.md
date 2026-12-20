# MCP-PEL — repository engineering instructions

Read **docs/IMPLEMENTATION_BLUEPRINT.md** in full before implementing or planning a new milestone. This is the canonical product specification. MCP-PEL is the Model Context Protocol – Private Execution Layer, a standard-MCP-compatible policy-governed private compute and multi-application orchestration layer on DGX Spark, accessed from an enrolled Mac or other approved host.

## Working method

- Inspect the actual repository, existing architecture, test results, hardware profile and pinned upstream API/SDK versions. Treat proposed choices in the blueprint as ADR candidates, not already implemented behavior.
- Implement one reviewable vertical slice at a time. Start with synthetic data, a mock adapter and a private aggregate capability. Follow the roadmap, but do not defer fundamental security until the security-hardening phase.
- Before coding, write a short plan, acceptance criteria, risks, and proposed files. After coding, run actual lint, typing and tests; report real commands/results, failures, unresolved assumptions and next step. Update docs/status matrix. Never claim hardware support from mocks or a vendor playbook alone.
- Use typed Python (FastAPI, Pydantic, official pinned MCP SDK), explicit schemas, narrow interfaces, dependency injection, ADRs, durable PostgreSQL jobs and isolated runtime adapters as proposed. React/TypeScript for admin/operator console after backend safety works. Prefer modular monolith over premature microservices.
- Work with small commits. Do not silently change the security model. If a contract is ambiguous, resolve it in ADRs and ask for decisions affecting confidentiality, authorization or privileged effects.

## Mandatory security invariants

1. Default deny. Independently verify human/user, tenant, role, agent delegation, workload, device, host, purpose, time, scope, resource, operation, destination and approval. Never trust the prompt, model-generated plan, caller-supplied roles or a worker's claim as authority.
2. Enforce authorization at tool discovery, direct tool call, each DAG node/edge, effect, retry, release, artifact read and applicable cancellation. Child grants intersect parent grants. Revocation and expiry apply to in-flight work and releases.
3. Keep private data, raw prompts, intermediate values, embeddings, model artifacts and unapproved output behind the Spark boundary. No external model fallback in strict-local mode. A generic MCP host may transmit tool results to its LLM; use explicit approved output schemas and a separately authenticated managed viewer for private human-only artifacts.
4. Validate all ingress and egress deterministically where possible; protect against prompt injection, path traversal, arbitrary SQL/commands, SSRF, poisoned manifests, receiver confusion, side channels and repeated disclosure. Do not treat redaction or a risk score alone as a guarantee. Apply labels, lineage, bounded query families, cumulative release ledger and atomic check/release.
5. Only execute registered typed capabilities via pinned, approved adapters/profiles. Never expose unrestricted shell, Docker socket, filesystem, model runtime API, raw SQL, arbitrary graphs, code or install commands. No worker may bypass ingress/egress gates. Separate admin and data authority.
6. Use approved TLS/authentication for MCP transport, short-lived audience-bound credentials, scoped downstream workload credentials, secret mounts and protected key storage. No token forwarding to unrelated services, no plaintext private payloads in logs, no secrets in Git. Signed receipts attest recorded decisions and digests, not absence of leaks.
7. Do not run unreviewed privileged installs, destructive commands, arbitrary remote scripts, firewall/network changes, mass downloads or disruptive model/start/stop actions without explicit operator approval. Do not alter existing DGX Spark/EchoMind workloads. Use isolated synthetic fixtures; no employer/customer confidential data or code without permission.
8. Schedule measured unified-memory, GPU/CPU/disk/time budgets; preserve job isolation. Enforce cancellation, idempotency, timeout, recovery, bounded replan and cleanup. Fail closed or request narrow approval rather than weakening policy.

## Milestones

- P0: repo + decisions + schemas + fixtures + CI.
- P1: Mac MCP client/bridge → Spark gateway → safe synthetic aggregate, allow and deny.
- P2: real trusted identity, scoped policy, release contracts, ledger, receipts and negative tests.
- P3: registry, mock lifecycle, durable jobs, private artifact store and authorized cancellation.
- P4: approved Ollama and vLLM adapters, real hardware smoke tests; later TensorRT-LLM.
- P5: approved ComfyUI template, local VLM, local RAG/graph and managed artifacts.
- P6: bounded multi-adaptive DAG, PCAD, scheduling and comparable benchmarks.
- P7: training/quantization and isolated agent workers, expanded catalog.
- P8: operator UI, approvals, policy playground and authorized managed viewer.
- P9: security tests, actual Spark verification, installation docs, open-source release and limitations.

All 29 NVIDIA catalog workflows and all 74 broader playbook entries live in the blueprint. They are inventory candidates, not installed apps. Label each adapter proposed, mock-tested, device-verified, unsupported, or deferred. Confirm ARM64/GB10/CUDA support, license, pinned version, available memory, actual app API, health, resource profile, network, tests and release policy before enabling it.

## Initial task

Read the blueprint; propose the first milestone plan, file tree, acceptance tests and ADRs. Implement the P0/P1 synthetic vertical slice only after planning. Prove an authorized aggregate returns a minimal result and unauthorized raw records/direct calls do not. Stop and report findings before enabling real private data or broadly provisioning apps.
