# Voice conversation upgrade: the owner's requirement

Saved unchanged (owner, 2027-01-01). Findings and decisions: [ADR-0062](ADR/0062-voicechat-experiment.md).

---

MCP-PEL — Native Full-Duplex Voice Conversation Upgrade
Objective
The existing voice conversation experience is not performing satisfactorily. Integrate NVIDIA NemotronLabs VoiceChat 11B as a new native full-duplex conversation engine for MCP-PEL, running entirely on my NVIDIA DGX Spark.
The objective is to achieve natural, responsive, interruption-aware conversations with reliable tool calling and access to MCP-PEL's existing capabilities.
1. Research and reference implementations
Before implementation, thoroughly study:

* NVIDIA model: https://huggingface.co/nvidia/NVIDIA-NemotronLabs-VoiceChat-11B
* DGX Spark implementation: https://github.com/pipecat-ai/nemotron-voicechat-dgx-spark
* NVIDIA NeMo reference: https://github.com/NVIDIA-NeMo/Speech/tree/nemotron-labs-voicechat
* NVIDIA Spark playbooks: https://build.nvidia.com/spark

Reuse validated implementations, optimizations and deployment procedures wherever appropriate. Do not reinvent components unnecessarily.
Review licensing, dependencies, ARM64 and GB10 compatibility, resource consumption and security before adoption.
2. Evaluate the existing system
Read the existing MCP-PEL voice architecture, services, APIs, workspace UI, model lifecycle management, permissions, conversation storage and tool execution mechanisms.
Identify why the current conversation experience is poor, including:

* Speech recognition latency.
* Time to first audible response.
* Unnatural pauses.
* Turn-taking and interruption handling.
* Speech quality.
* Tool selection and execution.
* Conversation context retention.
* Concurrent resource utilization.

Record baseline measurements before making changes.
3. Integrate NemotronLabs VoiceChat 11B
Introduce it as a managed, interchangeable voice backend.
Implement:

* Continuous listening and speaking.
* Natural turn-taking.
* User interruptions and immediate playback cancellation.
* Background tool execution.
* Streaming audio input and output.
* Live conversation transcription.
* Context-aware responses.
* Session recovery.
* Microphone noise handling and echo cancellation.
* Secure WebRTC or an appropriately validated streaming transport.

Evaluate the Pipecat DGX Spark implementation first. Verify which native full-duplex behaviors are preserved by its modified serving architecture.
Keep the existing speech-to-text, LLM and text-to-speech pipeline as a fallback.
4. Intelligent tool calling
Do not expose the entire MCP-PEL tool registry directly to VoiceChat.
NVIDIA recommends no more than five tools per session. Implement a small set of typed, policy-controlled dispatch tools, such as:

1. `resolve_request` — Delegate complex requests to the existing Qwen4 planner.
2. `retrieve_knowledge` — Retrieve authorized document and knowledge graph information.
3. `get_task_status` — Retrieve the progress and approved results of background jobs.
4. `manage_task` — Cancel or request changes to an authorized task.
5. `request_confirmation` — Obtain explicit approval before sensitive actions.

Reconcile these proposed interfaces against the existing repository before implementing them.
Through these dispatch tools, the voice assistant should be able to use existing MCP-PEL capabilities without bypassing its security architecture.
Qwen4 must remain the primary reasoning, planning and complex decision-making model.
Support asynchronous task execution so that the assistant can acknowledge a request, perform authorized background work, continue the conversation and communicate approved results when available.
Never allow a voice model to independently authorize actions or access unrestricted APIs, shell commands, databases or administrative services.
5. Prompt and context management
Develop a configurable voice system prompt covering:

* Assistant identity and personality.
* Natural conversational behavior.
* Concise spoken responses.
* Tool selection.
* Clarification of ambiguous requests.
* Handling of interruptions.
* Confirmation of sensitive actions.
* Accurate communication of task status.
* Prevention of fabricated results.

Start with approximately 2,000–4,000 ASCII characters and benchmark larger prompts of 8,000 and 16,000 characters.
Do not assume a maximum supported prompt length without verification.
Implement authorized external conversation memory, rolling summaries and session rollover to address the model's limited long-duration audio context.
Measure whether these mechanisms preserve context without harming conversational responsiveness.
6. Security and privacy
Preserve all existing MCP-PEL security guarantees:

* Keycloak authentication.
* Cedar authorization.
* User, device and agent permissions.
* Artifact access restrictions.
* Disclosure limits.
* Signed receipts and audit logging.
* Session revocation.
* Emergency stop.
* Strict-local operation.

Every sensitive result must pass the existing release checks before it can be spoken, streamed or displayed.
Ensure that microphone data, recordings, transcripts and conversation history follow explicit retention and authorization policies. Do not retain raw audio by default.
No external AI APIs or unauthorized network calls.
7. Workspace UI integration
Upgrade the existing conversation interface rather than creating a disconnected application.
Support:

* Full-duplex voice mode.
* Live listening and speaking indicators.
* Real-time transcripts.
* Background task progress.
* Tool execution cards.
* Approval requests.
* Stop, mute and interruption controls.
* Voice backend selection.
* Automatic fallback with visible status.
* Conversation history.
* Responsive Mac, phone and tablet layouts.

All inference and processing must remain on the DGX Spark. Client devices should act as secure interaction terminals.
8. DGX Spark optimization
Integrate the new backend with existing:

* Application lifecycle management.
* GPU and unified memory reservations.
* CPU resource management.
* Thermal monitoring.
* Workload priorities.
* Docker and supported Kubernetes deployment profiles.
* Health monitoring.
* Idle unloading and failure recovery.

Evaluate the reference implementation's quantization, patched vLLM runtime and CPU audio codec optimizations.
Do not introduce unverified optimizations directly into the stable production configuration.
Respect existing thermal restrictions. Do not perform sustained GPU testing until the Spark's cooling condition has been verified.
9. Benchmarking and acceptance
Extend PEL-Bench with a dedicated conversation benchmark suite.
Compare the existing voice pipeline against NemotronLabs VoiceChat 11B using identical scenarios wherever possible.
Measure:

* First audible response latency.
* Median and P95 conversational latency.
* Interruption response time.
* Audio frame processing time.
* Real-time processing factor.
* Speech recognition accuracy.
* Tool selection accuracy.
* Tool execution success rate.
* Conversation context retention.
* Natural turn-taking.
* GPU and CPU memory consumption.
* Temperature and power consumption.
* Long-session stability.
* Performance while Qwen4 performs background work.

Include tests for unauthorized tool calls, prompt injection, permission revocation, interrupted actions, duplicate execution and sensitive audio disclosure.
Aim for sub-second conversational responses where hardware permits, but report actual measured results rather than claiming unverified performance.
10. Development procedure

1. Audit the existing implementation.
2. Save this requirement as a version-controlled architectural plan.
3. Research and validate the reference implementation.
4. Record baseline performance.
5. Implement an isolated experimental backend.
6. Integrate policy-controlled tool dispatch.
7. Integrate conversation memory and workspace UI.
8. Run functional, security and performance tests.
9. Compare results with the existing backend.
10. Promote NemotronLabs VoiceChat only if it demonstrates measurable improvements and satisfies security requirements.

Maintain backward compatibility. Do not remove existing working functionality.
Document every architectural decision, dependency, configuration, limitation and benchmark result.
Save progress and handoff documentation after each phase so future Claude Code sessions can resume without losing context.
Ask me only when a genuine decision, download authorization, privileged installation or hardware intervention is required.
Begin by auditing the existing conversation implementation and preparing the integration plan. Proceed with implementation once prerequisites are satisfied.
The final objective is not merely to run a new speech model, but to deliver a secure, natural, intelligent, full-duplex conversational interface capable of operating MCP-PEL's entire authorized application ecosystem.
