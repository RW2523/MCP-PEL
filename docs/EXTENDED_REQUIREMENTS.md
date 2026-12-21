# MCP-PEL extended product requirements (owner, 2026-12-21)

Saved as the owner gave them, unchanged below the line. The evaluation against the current
implementation, the reconciliation with existing tools and the phases are in
[EXTENDED_ROADMAP.md](EXTENDED_ROADMAP.md).

**Gate (owner's instruction):** do not begin implementing any of this until the original MVP
acceptance report is completed, the remaining GPU tests pass, Mac-to-Spark connectivity is
verified, and the owner explicitly approves the stable MVP baseline. Preserve all existing
functionality, architecture, security guarantees and regression tests.

---

## 1. Implementation discipline

- Implement once the basic workflow is done.

## 2. NVIDIA DGX Spark playbook integration

Use the official NVIDIA DGX Spark playbooks as the primary implementation references:
https://build.nvidia.com/spark

Before implementing an application adapter:

- Read the corresponding NVIDIA playbook completely.
- Understand installation, dependencies, configuration, model requirements, supported hardware
  and execution procedures.
- Reuse official containers, scripts, SDKs and documented configurations wherever appropriate.
- Validate compatibility with the actual DGX Spark hardware, ARM64 architecture, installed CUDA,
  drivers and available memory.
- Record the playbook URL, version, implementation decisions and validation results.
- Avoid reinventing functionality provided by established open-source projects.

## 3. Real-time vision integration

Integrate the Live VLM workflow with the following proposed capabilities:

66. `start_vision_stream`: start a private live camera or video analysis session.
67. `update_vision_prompt`: update instructions during an active session.
68. `get_vision_stream_results`: release authorized observations.
69. `stop_vision_stream`: terminate the session and release resources.
70. `benchmark_vision_models`: benchmark accuracy, latency and resource consumption.

Requirements:

- Local vision processing.
- Support for Mac camera or authorized video sources.
- Session-based permissions.
- Configurable frame sampling.
- GPU-aware scheduling.
- No recording or retention unless explicitly authorized.
- Policy-controlled release of observations, images and video.
- Automatic session termination on permission expiry or revocation.

## 4. Specialized agent workflows

Integrate applicable capabilities from NVIDIA NemoClaw, OpenClaw and Hermes.

71. `generate_news_digest`: generate scheduled briefings from approved sources.
72. `review_presentation`: review presentations for accuracy, consistency and accessibility.
73. `negotiate_calendar`: coordinate meetings with explicit authorization.
74. `start_coding_session`: launch an isolated coding agent.
75. `schedule_agent_task`: schedule authorized agent workflows.
76. `send_agent_notification`: send approved notifications through configured channels.

Implement these as reusable workflow templates where possible rather than duplicating the
execution engine. All external network access, communications and modifications must follow
MCP-PEL authorization and approval policies.

## 5. Agent isolation using NVIDIA OpenShell

77. `create_sandbox`: create a policy-controlled isolated environment.
78. `get_sandbox_status`: inspect sandbox health and resource consumption.
79. `validate_sandbox_policy`: validate configured isolation restrictions.
80. `destroy_sandbox`: terminate and clean up sandbox resources.

Requirements:

- Filesystem isolation.
- Process isolation.
- Network allowlisting and default-deny egress.
- CPU, memory and execution limits.
- Task-specific permissions.
- Temporary credential injection where authorized.
- Automatic cleanup.
- Execution auditing.
- Compatibility with existing MCP-PEL sandbox interfaces.

Evaluate OpenShell against the existing sandbox implementation. Integrate it as an optional
backend where it provides measurable benefits.

## 6. Kubernetes and container orchestration

Introduce a modular orchestration layer capable of managing multiple applications, containers,
workers and execution environments.

Evaluate:

- Existing Docker Compose architecture.
- Lightweight Kubernetes using K3s.
- Kubernetes Jobs and Deployments.
- NVIDIA Container Toolkit.
- Compatible NVIDIA GPU Operator or device integration components.

Validate every component on DGX Spark before adoption.

Support two deployment modes:

1. Standalone mode: Docker-based deployment.
2. Orchestrated mode: Kubernetes-based deployment.

Both modes must use the same MCP-PEL interfaces, job lifecycle and security policies.

Proposed operational capabilities:

81. `get_orchestrator_status`
82. `list_worker_nodes`
83. `get_worker_status`
84. `scale_workers`
85. `list_running_containers`
86. `get_container_status`
87. `restart_worker`
88. `drain_worker`
89. `get_workload_status`
90. `get_worker_metrics`

Administrative orchestration functions must not be exposed to ordinary users or unrestricted AI
agents.

## 7. Multi-worker execution system

Create specialized worker pools for:

- LLM inference.
- Embeddings.
- Document extraction and OCR.
- Vision and image processing.
- Audio transcription and generation.
- Video processing.
- Data analytics.
- Model training.
- Agent execution.
- Simulation.
- General CPU workloads.

Requirements:

- Parallel execution.
- Priority-based scheduling.
- Resource-aware worker selection.
- Durable job queues.
- Backpressure and bounded concurrency.
- Automatic worker recovery.
- Idempotent execution.
- Checkpointing for supported long-running workloads.
- Cancellation and deadline enforcement.
- Authorization revalidation before execution and result release.
- Protection against duplicate execution.
- Workload isolation.
- Automatic scaling within available hardware resources.

Reuse the current durable job system rather than introducing a second independent job lifecycle.

## 8. Unified system resource manager

Build a centralized resource manager that continuously monitors and manages the DGX Spark.

**GPU management:** GPU utilization; GPU temperature; GPU power consumption; GPU process
monitoring; GPU memory allocations; active models; memory reservations; model loading and
unloading; GPU workload scheduling.

**Unified memory management.** DGX Spark uses unified system memory. Account for CPU and GPU
workloads sharing physical memory: available physical memory; application memory usage; model
weights; KV cache consumption; temporary inference allocations; worker memory requirements;
reserved memory and safety headroom; memory pressure; out-of-memory prevention; controlled model
eviction. Do not treat CPU RAM and GPU memory as completely independent physical memory pools.

**Storage management:** total and available disk capacity; model storage; container image
storage; private artifact storage; database storage; temporary workspace storage; cache
management; storage quotas; retention policies; safe cleanup; encrypted storage and key
management.

**System health management:** CPU utilization; system load; available thermal sensor readings;
GPU and CPU temperatures where supported; network throughput; container health; worker health;
disk health; power consumption where measurable; service availability.

Unsupported telemetry must be reported as unavailable rather than fabricated.

## 9. Proposed resource management capabilities

91. `get_gpu_status`: GPU health and utilization.
92. `get_memory_status`: unified memory availability and consumption.
93. `get_storage_status`: storage capacity and usage.
94. `get_thermal_status`: available temperature readings.
95. `get_power_status`: available power consumption metrics.
96. `get_resource_reservations`: active compute and memory reservations.
97. `estimate_job_resources`: estimate workload resource requirements.
98. `get_model_memory_usage`: monitor loaded model memory.
99. `get_resource_forecast`: estimate upcoming resource pressure.
100. `optimize_model_loading`: recommend or perform authorized model eviction and loading.
101. `get_storage_breakdown`: categorize storage consumption.
102. `manage_storage_quota`: configure authorized storage limits.
103. `cleanup_storage`: safely remove eligible expired or unused artifacts.
104. `get_system_health`: consolidated infrastructure health.
105. `get_system_alerts`: active resource and infrastructure alerts.

Reconcile these proposed capabilities with the existing API registry. Preserve existing
identifiers and avoid overlapping APIs.

## 10. Intelligent resource-aware planning

Enhance the existing local AI planner so that it considers: user and agent permissions;
application availability; model suitability; available compute; available unified memory; GPU
utilization; storage availability; thermal conditions; task priority; estimated execution
duration; current worker availability; privacy and disclosure constraints.

The AI planner may recommend an execution strategy, but deterministic policy enforcement and
resource admission controllers must retain final authority.

## 11. Observability

Evaluate established open-source monitoring components, including Prometheus, Grafana,
OpenTelemetry, Node Exporter and NVIDIA-compatible GPU telemetry exporters. Use supported
alternatives when a component is incompatible with DGX Spark.

Implement structured logs, metrics, health checks, alerts and execution tracing without exposing
private prompts, documents, credentials or sensitive results.

## 12. Security requirements

Every new component must preserve MCP-PEL's fundamental security architecture: default-deny
authorization; Keycloak identity management; Cedar policy enforcement; least-privilege execution;
private data processing; controlled information disclosure; signed execution and release
receipts; auditable operations; permission revocation; encrypted communications; appropriate
encryption at rest; secure secrets management; restricted network access.

Kubernetes, OpenShell, Docker workers and application adapters must never provide a bypass around
MCP-PEL's authorization or release gateway.

Resolve previously identified security defects before enabling external access or processing
real sensitive data.

## 13. Testing and acceptance criteria

For every new component, implement: unit tests; integration tests; security tests; concurrency
tests; resource exhaustion tests; failure recovery tests; permission revocation tests;
cross-user isolation tests; performance benchmarks; actual DGX Spark hardware validation.

Do not claim a feature is implemented, compatible or production-ready until verified.

## 14. Immediate instructions (as given)

The immediate task is not to implement all these requirements. Instead:

1. Save these requirements persistently.
2. Review them against the current implementation.
3. Update the master architecture and implementation roadmap.
4. Identify dependencies, duplicated capabilities and technical risks.
5. Define incremental implementation and acceptance criteria.
6. Complete the current Phase 7 implementation.
7. Incorporate these additions into the subsequent phases.

Maintain backward compatibility and avoid unnecessary architectural changes. The ultimate
objective is to build MCP-PEL into a modular, resource-aware, privacy-preserving AI execution
platform that securely exposes the capabilities of NVIDIA DGX Spark to authorized MCP hosts,
users and agents.
