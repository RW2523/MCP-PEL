# Architecture decision records

One file per decision. A record is **Proposed** until the decision is made, **Accepted** once it is
made and reflected in code, and **Superseded** when a later record replaces it. Decisions that
affect confidentiality, authorization or privileged effects are made by the project owner, not by
the implementer.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-architecture-and-package-boundaries.md) | Architecture and package boundaries | Accepted (P0) |
| [0002](0002-mcp-sdk-and-transport.md) | MCP SDK, protocol revision and transport | Accepted (P0 pin, P1 server API and transport) |
| [0003](0003-private-network-and-tls.md) | Private network path and TLS | Accepted (D2, 2026-12-20); tailnet bind not yet approved |
| [0004](0004-identity-and-token-model.md) | Identity provider and token model | Accepted (D4: Keycloak, 2026-12-20) |
| [0005](0005-policy-engine-and-decision-interface.md) | Policy engine and decision interface | Accepted (D3: Cedar, 2026-12-20) |
| [0006](0006-storage-and-job-queue.md) | Storage and durable job queue | Accepted for P2 (PostgreSQL); jobs in P3 |
| [0007](0007-receipts-and-audit.md) | Signed receipts and audit log | Accepted for P2 |
| [0008](0008-error-contract.md) | Error contract | Accepted (P0) |
| [0009](0009-gateway-request-pipeline.md) | Gateway request pipeline and enforcement order | Accepted (P1) |
| [0010](0010-worker-isolation-baseline.md) | Worker isolation baseline | Accepted (P3.7) |
| [0011](0011-adapter-backed-jobs.md) | Adapter-backed jobs and the first inference capability | Accepted (P4.2) |
| [0012](0012-planner-execution.md) | Connecting the planner to live execution (`ask`) | Accepted (P4.5) |
| [0013](0013-document-search.md) | Document search and cited answers | Accepted (P5.3) |
| [0014](0014-comfyui-image-generation.md) | Private image generation with ComfyUI | Accepted (P5.4) |
| [0015](0015-workflows.md) | Bounded multi-step workflows | Accepted (P6.1) |
| [0016](0016-pcad-and-approvals.md) | PCAD ranking, predicate releases and digest-bound approvals | Accepted (P6.3) |
| [0017](0017-agent-workers-openshell.md) | Bounded agent workers with OpenShell-sandboxed computation | Accepted (P7) |
| [0018](0018-console-and-managed-viewer.md) | Operator console and managed viewer | Accepted (P8) |
| [0019](0019-write-authority.md) | Write authority checked on its own | Accepted (stabilization R05) |
| [0020](0020-resource-manager-and-observability.md) | Unified resource manager and observability | Accepted (E1) |
| [0021](0021-worker-pools.md) | Worker pools on the existing job system | Accepted (E2) |
| [0022](0022-sandbox-backends.md) | Sandbox backends for agent computation | Accepted (E3) |
| [0023](0023-coder-agent.md) | The coder agent profile | Accepted (E3) |
| [0024](0024-live-vision-sessions.md) | Live vision sessions | Accepted (E4) |
| [0025](0025-internal-agent-workflows.md) | Internal agent workflows: schedules and presentation review | Accepted (E5a) |
| [0026](0026-resource-aware-planning.md) | Resource-aware planning | Accepted (E7) |
| [0027](0027-egress-gateway.md) | Egress gateway and external-effect workflows | Accepted (E5b) |
| [0028](0028-orchestrated-mode.md) | Orchestrated mode on a locked-down K3s | Accepted (E6) |
| [0029](0029-confined-steps-and-budgets.md) | Confined adapter steps and workload budgets | Accepted (final stabilization) |
| [0030](0030-monitoring.md) | Prometheus and Grafana monitoring | Accepted (final stabilization) |
| [0031](0031-hr-managed-view.md) | HR managed record view (viewer only) | Accepted (owner, 2026-12-23) |
| [0032](0032-final-remediation.md) | Final security and reliability remediation | Accepted (owner, 2026-12-23) |
| [0033](0033-f1-foundation-and-essential-capabilities.md) | F1 foundation completion and the essential capabilities | Accepted (owner, 2026-12-24) |
| [0034](0034-f2-tensorrt-llm-and-backend-selection.md) | F2 TensorRT-LLM, the common text operation and measured backend selection | Accepted (owner, 2026-12-24) |
| [0035](0035-w1-workspace-foundation.md) | W1 workspace foundation | Accepted (owner, 2026-12-24) |
| [0036](0036-w2-conversations.md) | W2 conversations | Accepted (2026-12-24) |
| [0037](0037-w3-knowledge-graph.md) | W3 knowledge graph and GraphRAG | Accepted (owner: PostgreSQL tables, 2026-12-24) |
| [0038](0038-w3-video-generation.md) | W3 video generation with Wan 2.2 TI2V 5B | Accepted (owner: Wan 2.2 5B download, 2026-12-24) |
| [0039](0039-w4-automation-workspace.md) | W4 agents, coding and automation in the workspace | Accepted (NOCA undecided, 2026-12-24) |
| [0040](0040-d1-adapter-sdk.md) | D1 application adapter SDK and certification | Accepted (2026-12-26) |
| [0041](0041-d1-disclosure-preview-and-execution-cache.md) | D1 disclosure preview and policy-scoped execution cache | Accepted (owner, 2026-12-26) |
| [0042](0042-d1-openapi-importer.md) | D1 OpenAPI importer: drafts for local applications only | Accepted (owner, 2026-12-26) |
| [0043](0043-d1-mcp-bridge.md) | D1 MCP server bridge | Accepted (owner, 2026-12-26) |
| [0044](0044-w5-mobile-and-live-interaction.md) | W5 mobile and live interaction | Accepted (owner, 2026-12-27); microphone built in 0050 |
| [0045](0045-private-application-api.md) | Private application API | Decisions accepted (owner, 2026-12-27); AP1–AP4 built |
| [0046](0046-relation-evidence-contradictions-export.md) | Graph relations need evidence; contradictions, cut-offs, export | Accepted (2026-12-27); run on the GB10 (2026-12-29), recall measured on one short text only |
| [0047](0047-structured-output.md) | `generate_structured_output` | Accepted (2026-12-27); three examples run on the GB10 (2026-12-29) |
| [0048](0048-computer-automation-contract.md) | Computer automation: targets, effects, two approvals (NOCA step N1) | Accepted (2026-12-29); simulated target only |
| [0049](0049-jpeg-scans-and-scanned-pdfs.md) | JPEG scans and scanned PDFs | Accepted (2026-12-29); run on the GB10 |
| [0050](0050-speech-and-voice.md) | Speech and voice | Accepted (2026-12-30); run on the GB10 with synthetic sentences |
| [0051](0051-recorded-video.md) | Recorded video: rebuilt, looked at and cut in a confined step | Accepted (2026-12-31) |
| [0052](0052-private-applications.md) | Calls to registered private applications | Accepted (2026-12-31); no real application registered |
| [0053](0053-heat-pacing.md) | Long video work pauses while the board is hot | Accepted (2026-12-31) |
| [0054](0054-document-collections.md) | Document collections | Accepted (2026-12-31) |
| [0055](0055-retrieval-strategies.md) | Keyword, vector, graph and hybrid retrieval | Accepted (2026-12-31); vector and hybrid quality not measured yet |
| [0056](0056-cited-summaries-and-comparisons.md) | Cited summaries and comparisons | Accepted (2026-12-31); not run with the real model |
| [0057](0057-coder-test-output-and-graph-deletion.md) | Coder test output, and deleting a graph by itself | Accepted (2026-12-31) |
| [0058](0058-extended-planner.md) | More tools for the Auto planner | Accepted (2026-12-31); off until measured |
| [0059](0059-planner-speed-switches.md) | Speed switches for the planner's vLLM server | Accepted (2026-12-31); all off, none measured |
| [0060](0060-tools-in-the-chat.md) | Every permitted tool from the chat | Accepted (2027-01-01) |
| [0061](0061-model-stays-loaded-and-previews-in-the-page.md) | The main model stays loaded; previews in the workspace page | Accepted (2027-01-01) |
| [0062](0062-voicechat-experiment.md) | NVIDIA VoiceChat 11B as an isolated experiment | Accepted as an experiment (2027-01-01) |
| [0063](0063-written-answers-as-they-are-written.md) | A written answer shows while it is written | Accepted (2027-01-01) |
