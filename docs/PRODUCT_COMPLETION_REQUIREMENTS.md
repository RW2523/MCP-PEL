# MCP-PEL product completion requirements (owner, 2026-12-24)

Saved as the owner gave them, unchanged below the line. The workspace sections are also kept on
their own in [WORKSPACE_REQUIREMENTS.md](WORKSPACE_REQUIREMENTS.md). The reconciliation with the
implementation, the classification of every requirement and the consolidated roadmap are in
[PRODUCT_ROADMAP.md](PRODUCT_ROADMAP.md).

**Order (owner's instruction, 2026-12-24):** Stage 1 (the final security and reliability
remediation, ADR-0032) first, to a stable verified baseline. Stage 2 (this document) is saved now
and implemented only after Stage 1 passes its acceptance criteria. TensorRT-LLM, NVIDIA NOCA,
knowledge graphs, GraphRAG and video generation are mandatory. Continue autonomously; ask only
for genuine manual intervention, administrative permission or a significant decision. Preserve
all existing functionality and progress documentation; do not duplicate implementations or weaken
security to go faster.

---

MCP-PEL — Unified Product Completion and Private AI Workspace

1. Product vision

MCP-PEL is a self-hosted, privacy-first AI execution and orchestration platform powered by NVIDIA DGX Spark.

The complete product must support three independent access methods:

1. Private conversational web workspace accessible from authorized Macs, phones, tablets and computers.
2. Standards-compatible MCP server for external MCP hosts and AI agents.
3. Scoped application APIs for future desktop, mobile, automation and enterprise integrations.

All three access methods must share the same secure execution architecture.

AI inference, data processing, application execution, model orchestration and computationally intensive workloads must run on DGX Spark by default.

Client devices should primarily handle the interface, input capture, secure communication and result rendering.

The final product must remain independently usable as an MCP server without requiring the web workspace.

2. Preserve existing work and requirements

Before implementation:

* Read CLAUDE.md, the original blueprint, acceptance reports, extended requirements, extended roadmap and implementation status.
* Inspect the existing source code and actual MCP registry.
* Complete currently running development and stabilization work.
* Do not interrupt running tests.
* Do not unnecessarily redesign existing functionality.
* Save these requirements into docs/PRODUCT_COMPLETION_REQUIREMENTS.md.
* Save workspace requirements into docs/WORKSPACE_REQUIREMENTS.md.
* Create a consolidated implementation roadmap.
* Update CLAUDE.md with references to these documents.
* Maintain persistent progress tracking across development sessions.

Resolve the discrepancy between the previously reported 38 MCP tools and the supplied inventory containing 36 entries.

Generate the authoritative capability inventory directly from the implementation.

Classify every requirement as implemented, verified, partial, missing, blocked or deferred.

3. F1 — Foundation completion

Complete all outstanding security, infrastructure and implementation requirements.

Implement or verify:

* CPU budget management.
* GPU workload admission and scheduling.
* Unified memory management.
* Storage quotas and cleanup.
* Isolated execution workers.
* Persistent worker scaling and draining settings.
* Docker deployment compatibility.
* Kubernetes application compatibility.
* Prometheus and Grafana monitoring where supported.
* Authorized model fallback.
* Emergency stop.
* Permission revocation.
* Secure multi-format file ingestion.
* Data lineage tracking.
* Planner cancellation and deadlines.
* Real resource forecasting.
* Application startup, shutdown and recovery.

Verify the Kubernetes networking fix on the running system.

Distinguish enforceable hardware limits from admission controls, estimates and scheduling policies.

Maintain the stronger OpenShell isolation profile as the default.

4. Essential capability completion

Implement or reconcile the following semantic capabilities:

1. list_models — Discover authorized local models.
2. get_model_status — Check model availability and loading state.
3. generate_embeddings — Generate policy-authorized local embeddings.
4. analyze_document — Process supported PDF, DOCX, PPTX, spreadsheets and scanned files.
5. request_access — Request additional authorization.
6. get_access_status — Track permission requests.
7. get_my_permissions — Discover effective permissions.
8. verify_receipt — Verify signed execution or disclosure receipts.
9. get_disclosure_status — View authorized disclosure limits.
10. preview_execution — Preview execution plans and sensitive actions.
11. validate_workflow — Validate workflow inputs, permissions and dependencies.
12. get_system_status — Return authorized system health information.

Reuse existing internal services, operator functions and MCP tools where practical.

Do not expose sensitive embeddings, private metadata or unrestricted administrative functionality.

Execution previews must not perform unapproved actions. Approved plans must be revalidated before execution.

5. F2 — NVIDIA TensorRT-LLM integration

TensorRT-LLM is a mandatory integration.

References:

* https://build.nvidia.com/spark
* https://github.com/NVIDIA/dgx-spark-playbooks/blob/main/nvidia/playbook-trt-llm/README.md
* https://github.com/NVIDIA/TensorRT-LLM

Objectives

* Integrate TensorRT-LLM as an optimized local inference backend.
* Preserve Ollama and vLLM.
* Introduce a common inference backend interface.
* Allow the planner to select an authorized backend based on task requirements, compatibility, latency and resources.
* Improve inference performance where measured benchmarks demonstrate benefits.

Requirements

* Validate GB10, ARM64, CUDA and driver compatibility.
* Select at least one officially supported model as the initial hardware-validated implementation.
* Evaluate compatibility with existing Qwen models.
* Support approved pre-optimized model formats and precisions.
* Support text generation and streaming where available.
* Support structured outputs and tool-oriented generation where supported.
* Implement lifecycle management, health checks and idle shutdown.
* Implement concurrency controls, batching and memory reservations.
* Integrate cancellation and timeout handling.
* Prevent direct unauthorized access to the inference endpoint.
* Support Docker and evaluate Kubernetes compatibility.

Do not replace a working inference backend until the replacement has been validated.

Benchmarking

Compare TensorRT-LLM, vLLM and Ollama using comparable models, precision, prompts and context settings where possible.

Measure:

* Time to first token.
* Tokens per second.
* End-to-end latency.
* Concurrent throughput.
* Unified memory usage.
* Cold-start and warm-start latency.
* Long-context performance.
* Model answer quality.
* Tool-selection accuracy where relevant.

Use measured results for backend selection. Do not assume TensorRT-LLM is always faster for every workload.

Proposed capabilities

* list_inference_backends
* compare_inference_backends
* benchmark_model
* evaluate_model

Expose administrative backend loading and configuration only through authorized management interfaces.

6. W1–W6 — MCP-PEL Private AI Workspace

Build a modern, responsive conversational workspace that uses the existing MCP-PEL execution platform.

Recommended technologies:

* React.
* TypeScript.
* Vite.
* Tailwind CSS.
* Progressive Web App architecture.
* Responsive layouts.
* Light and dark themes.
* Accessible navigation.

Do not reproduce proprietary interfaces exactly.

W1 — Workspace foundation

Implement:

* Keycloak authentication.
* Authorized device enrollment.
* Secure browser sessions.
* Responsive navigation.
* Connection status.
* Capability discovery.
* Model discovery.
* User preferences.
* Role-specific functionality.
* Device and session management.

Preserve private network access through the existing Tailscale architecture.

W2 — Intelligent conversations

Implement:

* New conversations.
* Conversation history.
* Search, rename and delete.
* Cross-device continuation.
* Project organization.
* Automatic model and backend selection.
* Manual authorized model selection.
* Conversation context management.
* Optional policy-scoped memory.
* Local text generation.
* Structured responses.
* Markdown, code, tables and appropriate result renderers.
* Progress indicators.
* Cancellation and retries.
* Signed receipts.
* Execution previews.

Reuse the existing planner, inference adapters, job engine and capability registry.

The user should be able to describe a task naturally without manually selecting MCP tools.

Only release validated content. Do not send unchecked intermediate model output to the browser.

W3 — Knowledge and creative workspace

Implement:

* Private file uploads.
* Document validation.
* PDF, DOCX, PPTX, spreadsheet and image extraction.
* OCR for supported scanned documents.
* Existing Qdrant integration.
* Private knowledge collections.
* Document search.
* Cited document answers.
* Source previews.
* Document comparisons and summaries.
* Knowledge graph generation and visualization.
* Graph-based retrieval.
* Private artifact management.
* Image analysis.
* ComfyUI image generation.
* Video generation interface.
* Asset retention and deletion.
* Authorized downloads.

Reuse the existing artifact store and document intelligence components.

Extend the artifact ingestion mechanism to support properly validated binary document formats.

7. Mandatory knowledge graph and GraphRAG integration

Use NVIDIA txt2kg as the primary implementation reference.

References:

* https://build.nvidia.com/spark/txt2kg
* https://github.com/NVIDIA/dgx-spark-playbooks

Objectives

Create a private knowledge layer that complements existing vector-based RAG.

The system should understand relationships between entities, documents, events, organizations, people, concepts and other authorized information.

Requirements

* Extract subject-predicate-object triples locally.
* Perform entity recognition and relationship extraction.
* Normalize entities and resolve duplicates where feasible.
* Select a compatible graph database, evaluating Neo4j and ArangoDB against the current requirements and licenses.
* Store graph information privately.
* Maintain document and excerpt provenance.
* Associate security labels and access permissions with graph data.
* Support graph traversal and relationship discovery.
* Support graph-based question answering.
* Combine graph retrieval with Qdrant vector retrieval.
* Support incremental graph updates.
* Remove or invalidate graph information when its source documents are deleted, changed or revoked.
* Track contradictory or uncertain relationships.
* Provide an interactive graph viewer in the workspace.
* Support authorized export of graph results.

The model must not treat inferred relationships as verified facts.

Graph-derived information must preserve source lineage, tenant isolation and disclosure restrictions.

Do not expose arbitrary graph database queries to untrusted agents.

Proposed capabilities

* build_knowledge_graph
* get_knowledge_graph_status
* list_knowledge_graphs
* query_knowledge_graph
* find_entity_relationships
* answer_from_knowledge_graph
* update_knowledge_graph
* delete_knowledge_graph

Consolidate overlapping operations where appropriate.

GraphRAG execution

Implement a controlled retrieval pipeline that can select:

* Vector retrieval.
* Keyword retrieval.
* Graph retrieval.
* Hybrid graph and vector retrieval.
* Relationship-based reasoning.

Evaluate the approaches using PEL-Bench with measured retrieval quality, citation accuracy, latency and resource usage.

8. W4 — Agents, coding and automation

Implement:

* Agent discovery and selection.
* Natural-language agent execution.
* Reviewed workflows.
* Workflow previews.
* Multi-step execution progress.
* Scheduled tasks.
* Job history.
* Approval center.
* Notification center.
* Registered repository selection.
* Coding-agent execution.
* Code diff viewer.
* Test-result viewer.
* Approval and application of proposed commits.
* NVIDIA NOCA computer automation.

Preserve the existing coder agent architecture.

9. Mandatory NVIDIA NOCA computer automation

Integrate NVIDIA Open Computer Agent as a specialized computer-use adapter.

Reference:

https://github.com/NVIDIA/NOCA

NOCA must complement existing MCP and API tools, not replace them.

Prefer deterministic APIs or registered application adapters when they can accomplish a task reliably. Use computer automation when an approved application lacks an appropriate API.

Supported automation

* Desktop application interaction.
* Browser interaction.
* GUI-based application workflows.
* Form completion.
* Reading approved on-screen information.
* Approved file interactions.
* Screenshot-based analysis.
* Navigation and interaction with graphical interfaces.
* Restricted terminal tasks within an isolated target environment.

Architecture

MCP-PEL planner → authorization → NOCA adapter → isolated OpenShell agent environment → separate isolated target machine or compatible VM → approved computer-use actions → validated results.

Verify that the required NOCA components and target virtualization/runtime are compatible with DGX Spark.

If local target provisioning is blocked by hardware or upstream compatibility, document the blocker and request approval for a compatible isolated target architecture.

Security requirements

* Do not provide unrestricted control of the Spark host.
* Do not automatically control my personal Mac or phone.
* Restrict automation to explicitly registered target environments.
* Use least-privilege target identities.
* Maintain task-specific filesystem and network restrictions.
* Protect credentials and secrets.
* Prevent access to unauthorized browser sessions.
* Treat webpage content and screenshots as untrusted inputs.
* Require human approval for consequential external actions.
* Record tool actions, session events and approval decisions.
* Apply screenshot and result disclosure policies.
* Implement cancellation, timeouts and automatic cleanup.
* Prevent unauthorized downloads, uploads and external messages.
* Enforce resource admission.
* Route model requests through approved local model interfaces.

Do not silently enable cloud models or remote services.

Proposed capabilities

* create_computer_session
* execute_computer_task
* execute_browser_task
* get_computer_session_status
* get_computer_task_result
* stop_computer_session

Use existing job tools for status, cancellation and result retrieval where possible.

Workspace integration

Provide a computer automation interface showing:

* Current automation task.
* Authorized target environment.
* Execution progress.
* Policy-filtered screenshots.
* Approved actions.
* Pending human approvals.
* Final result.
* Session stop control.

Do not expose unrestricted remote-desktop controls by default.

Validate NOCA using representative desktop and browser tasks with synthetic data.

10. W5 — Mobile and live interaction

Implement:

* Mobile-friendly conversations.
* Optional PWA installation.
* Explicit microphone and camera permissions.
* Existing live vision integration.
* Live session start, update and stop.
* Cross-device job monitoring.
* Mobile approvals.
* Responsive document, artifact and code viewers.
* Secure notification handling.

Long-running jobs should continue after browser disconnection when authorized.

Camera and microphone sessions must have explicit lifetimes, visible indicators and termination rules.

11. W6 — Workspace validation

Validate the complete workspace using:

* Mac browsers.
* iPhone and Android browsers where available.
* Desktop and tablet viewport sizes.
* Multiple authorized users.
* Multiple enrolled devices.
* Expired sessions.
* Revoked permissions.
* Interrupted connections.
* Concurrent jobs.
* Resource exhaustion.
* Invalid or malicious requests.

Verify workspace access and external MCP access against the same execution policies.

12. Workspace backend architecture

Implement or extend:

* Conversation manager.
* Context manager.
* Workspace API.
* Intent router.
* Model and backend router.
* Capability renderer.
* Session manager.
* Event manager.
* Project manager.
* Approval center.
* Notification manager.
* Preference manager.
* Application discovery.

The architecture must follow:

Authorized browser, MCP host or application client → secure transport → authenticated workspace API or MCP endpoint → shared authorization gateway → local planner → capability registry → resource admission → isolated execution → release validation → authorized response.

Do not create a second independent execution or security platform.

13. Private application API

Provide scoped application endpoints for:

* Conversations.
* Messages.
* Projects.
* Capabilities.
* Models.
* Inference backends.
* Private artifacts.
* Knowledge graphs.
* Computer automation sessions.
* Voice sessions.
* Video generation jobs.
* Job status and cancellation.
* Events.
* Approvals.
* Devices.
* Notifications.

Document authentication, authorization, schemas, API versioning, rate limits, idempotency and error handling.

External clients must receive only their explicitly authorized scopes.

14. A1 — Advanced AI capabilities

Implement or reconcile:

13. transcribe_audio — Local speech recognition.
14. generate_audio — Local speech generation.
15. start_voice_session — Start private interactive voice.
16. stop_voice_session — Terminate voice sessions.
17. analyze_video — Recorded-video understanding.
18. generate_structured_output — Schema-validated responses.
19. invoke_private_api — Invoke explicitly registered private APIs.
20. evaluate_model — Model accuracy and task evaluation.
21. benchmark_model — Model performance evaluation.

Speech and voice roadmap

Implement incrementally:

* Audio transcription.
* Audio generation.
* Turn-based voice conversations.
* Streaming speech recognition and synthesis.
* Full-duplex conversation where validated as feasible.
* Interruption handling.
* Voice-based RAG and GraphRAG.
* Voice commands for workflows.
* Voice commands for coding agents.
* Spoken task-completion notifications.

Voice instructions must follow exactly the same permission, approval and disclosure controls as text instructions.

15. Mandatory local video generation

Extend the existing ComfyUI adapter to support video generation.

References:

* https://build.nvidia.com/spark/comfyui/video-gen-workflow
* https://github.com/NVIDIA/dgx-spark-playbooks/blob/main/nvidia/playbook-comfyui/README.md
* https://github.com/NVIDIA/dgx-spark-playbooks/blob/main/nvidia/playbook-visual-gen-ai/README.md

Model evaluation

Evaluate supported local video-generation models and workflows, including:

* Wan.
* HunyuanVideo.
* LTX-2 and compatible variants.
* Other compatible models from official NVIDIA playbooks.

Select an initial model based on measured GB10 compatibility, output quality, memory requirements, generation latency, storage requirements and licensing.

Do not download every available video model.

Supported functionality

* Text-to-video.
* Image-to-video.
* Controlled video duration.
* Resolution selection.
* Frame-rate selection.
* Aspect-ratio configuration.
* Prompt-based generation.
* Approved seed and generation parameters.
* Workflow templates.
* Video preview and playback.
* Private video artifact storage.
* Authorized video export.
* Video generation history.
* Regeneration.
* Progress monitoring.
* Cancellation.
* Video analysis.

Proposed capabilities

* generate_video
* generate_video_from_image
* list_video_workflows
* estimate_video_resources
* process_video
* analyze_video

Reuse existing durable job status, result and cancellation tools.

Infrastructure requirements

Video generation must operate as an asynchronous workload.

Before starting a generation job:

* Measure available unified memory.
* Check required model storage.
* Reserve working storage.
* Check GPU availability and worker capacity.
* Estimate execution cost.
* Admit, queue or reject the workload.
* Unload eligible idle models when authorized.

Prevent uncontrolled concurrent GPU-heavy workloads.

Use approved ComfyUI workflow definitions and reviewed custom nodes. Do not permit arbitrary third-party node installation.

Validation

Generate real videos on DGX Spark using controlled test inputs.

Measure:

* Model loading time.
* Generation duration.
* Peak unified memory consumption.
* GPU utilization.
* Temporary storage consumption.
* Output resolution and frame count.
* Failure recovery.
* Cancellation latency.
* Result storage and playback.
* Resource cleanup.

Start with a hardware-compatible configuration and scale quality only after validation.

16. D1 — Open-source developer ecosystem

Application adapter SDK

Provide:

* Standard application manifest.
* Typed input and output schemas.
* Lifecycle hooks.
* Health checks.
* Resource declarations.
* Permission requirements.
* Information classification.
* Disclosure restrictions.
* Configuration and secret references.
* Cancellation handling.
* Adapter templates.
* Example integrations.
* Developer documentation.

Existing integrations should follow the shared adapter architecture.

OpenAPI importer

Generate draft adapters from approved OpenAPI specifications.

Require review before activation. Never automatically expand permissions or enable all imported endpoints.

MCP server bridge

Integrate approved third-party MCP servers behind MCP-PEL policies.

Maintain:

* Explicit capability registration.
* Permission mapping.
* Network restrictions.
* Schema validation.
* Output classification.
* Release validation.
* Audit records.

Treat external tool descriptions and returned content as untrusted.

Additional developer and privacy features

Implement:

* Policy simulator.
* Privacy disclosure preview.
* Policy-scoped execution cache.
* Adapter certification testing.
* Reproducible PEL-Bench.

Cache reuse must account for tenant, identity, permissions, data versions, model versions and disclosure restrictions.

17. NVIDIA integration discipline

Use https://build.nvidia.com/spark as the primary implementation reference.

For every application:

1. Read the applicable official playbook completely.
2. Understand dependencies and supported interfaces.
3. Verify ARM64, GB10, CUDA and driver compatibility.
4. Confirm license requirements.
5. Reuse established open-source components.
6. Integrate through the shared adapter interfaces.
7. Measure resource requirements.
8. Validate on the physical Spark.
9. Document installation and configuration.
10. Implement startup, shutdown and recovery.
11. Record limitations and compatibility evidence.

Do not blindly install packages or upgrade system drivers.

Do not mark an integration complete merely because its container starts.

18. Shared security architecture

Every new workspace feature, inference backend, graph database, computer agent, video model and application adapter must preserve:

* Keycloak authentication.
* Cedar authorization.
* Tenant and user isolation.
* Device identity.
* Agent delegation restrictions.
* Separate read, write, execute and release permissions.
* Default-deny policies.
* Restricted network access.
* Secret protection.
* Human approval for sensitive actions.
* Permission expiry and revocation.
* Signed receipts.
* Tamper-evident audit records.
* Controlled information disclosure.
* Data classification and lineage.
* Configurable retention.
* Strict-local execution.

The AI planner must never become the final security authority.

Neither the web workspace nor external applications may bypass the existing authorization and release gateway.

Keep all model and application processing local by default.

Disk encryption, backup-key protection and independent security review remain mandatory before production use with real sensitive information.

19. Mandatory versus deferred scope

The following are now explicitly mandatory:

* TensorRT-LLM.
* NVIDIA NOCA computer automation.
* Knowledge graphs and GraphRAG.
* Video generation.
* Private AI Workspace.
* Essential capability completion.
* Advanced local AI capabilities.
* Application adapter SDK.
* OpenAPI importer.
* MCP server bridge.

Do not classify these four NVIDIA integrations as optional or silently defer them again.

If an upstream or hardware limitation prevents a mandatory integration, preserve it as a blocked requirement with evidence, alternative approaches and a proposed resolution.

The following remain deferred until separately approved:

* Model training and fine-tuning.
* Standalone model quantization pipelines.
* Isaac Sim and robotics.
* Multi-Spark federation.

Use of existing compatible pre-quantized models for inference is allowed and does not require implementing a separate quantization product.

20. Dependency-aware development roadmap

Organize development into:

* F1 — Foundation stabilization and essential APIs.
* F2 — TensorRT-LLM inference integration.
* W1 — Workspace foundation.
* W2 — Intelligent conversations.
* W3 — Knowledge, GraphRAG and creative workspace.
* W4 — Agents, coding and NOCA automation.
* W5 — Mobile and live interaction.
* W6 — Workspace validation.
* A1 — Advanced speech, voice, video generation and AI capabilities.
* D1 — Developer ecosystem.
* R1 — Final release validation.

Reconcile these identifiers against existing project phase names.

Integrations may be implemented earlier when required by dependencies, but never at the cost of abandoning unresolved release-blocking defects.

21. Testing and acceptance criteria

Every feature must include:

* Unit tests.
* Integration tests.
* End-to-end tests.
* Security regression tests.
* Permission revocation tests.
* Cross-user and cross-tenant isolation tests.
* Concurrency tests.
* Resource exhaustion tests.
* Cancellation tests.
* Failure recovery tests.
* GPU validation.
* Performance benchmarks.
* Updated documentation.

Test both Docker and supported Kubernetes deployment modes.

Validate actual Mac-to-Spark and supported mobile-to-Spark workflows.

Run the entire regression suite against the same final revision.

Do not present mock integrations or untested hardware compatibility as completed functionality.

22. Persistent development memory

After every phase, update:

* CLAUDE.md.
* STATUS.md.
* Consolidated roadmap.
* Requirements traceability matrix.
* API and MCP tool registry.
* Application integration matrix.
* Architectural decisions.
* Test and benchmark reports.
* Known issues.
* Pending manual actions.

Record sufficient information for future Claude Code sessions to continue without repeating completed work.

23. Final deliverables

Provide:

* Complete product architecture.
* Verified feature inventory.
* Complete MCP and application API registry.
* Workspace user guide.
* Mac and mobile connection instructions.
* TensorRT-LLM benchmark report.
* NOCA automation validation report.
* Knowledge graph and GraphRAG evaluation.
* Video generation benchmark report.
* NVIDIA integration matrix.
* Developer SDK documentation.
* Security and privacy documentation.
* Complete test results.
* Resource management report.
* Reproducible installation instructions.
* Known limitations.
* Final acceptance report.
* Open-source release-readiness assessment.

24. Execution instructions

Work autonomously on routine implementation decisions.

Ask me only when physical access, credentials, administrative permissions, authorized downloads, destructive changes, significant architectural decisions or genuine external blockers require my input.

If one task is blocked, continue independent work.

Do not weaken existing security policies or bypass approval controls.

Do not push or publish new changes without authorization.

Start immediately by saving these requirements, reconciling them with the actual implementation and completing the current stabilization work.

Then implement the approved roadmap systematically.

The final objective is a reliable, extensible, privacy-first MCP server and AI workspace through which I can access the complete approved capabilities of NVIDIA DGX Spark from any authorized device.
