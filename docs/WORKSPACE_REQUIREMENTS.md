# MCP-PEL Private AI Workspace requirements (owner, 2026-12-24)

The workspace sections of [PRODUCT_COMPLETION_REQUIREMENTS.md](PRODUCT_COMPLETION_REQUIREMENTS.md),
copied unchanged below the line (sections 6, 8, 10–13 and the shared security architecture of
section 18, which every workspace feature must preserve). The knowledge graph (section 7), NOCA
(section 9), voice (section 14) and video (section 15) requirements the workspace presents stay in
the full document. Stage 2: implemented only after the Stage 1 baseline is validated. Roadmap and
classification: [PRODUCT_ROADMAP.md](PRODUCT_ROADMAP.md).

---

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
