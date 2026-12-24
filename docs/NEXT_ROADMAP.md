# Next approved development roadmap (recorded 2026-12-23)

The owner approved the "Unified Product Completion and Private AI Workspace" master prompt as the
next development roadmap, to start **only after** the final remediation is complete and the stable
baseline is validated (owner, 2026-12-23). Nothing here is started; everything is **proposed**.

**The master prompt itself is not in this repository.** It was not part of the conversation in
which this file was written; only its list of mandatory integrations was restated. Before
planning, the owner supplies the full text, and it is saved unchanged next to this file (as
`docs/EXTENDED_REQUIREMENTS.md` was), then evaluated and phased like `docs/EXTENDED_ROADMAP.md`.

## Mandatory integrations named by the owner

| Integration | Today in MCP-PEL | Notes for planning |
|---|---|---|
| TensorRT-LLM | deferred (P4 "later TensorRT-LLM") | ARM64/GB10 build, engine build time and memory, behind the model-agnostic inference interface |
| NVIDIA NOCA | deferred | only where desktop, browser or terminal interaction is genuinely needed, behind the gateway's sandbox and egress controls |
| Knowledge graphs and GraphRAG | txt2kg deferred by the owner (P7) | Qdrant and Ollama cover document search today; a graph store is a new data path with labels and lineage |
| Video generation | deferred (P5) | GPU pool, artifact sizes and quotas, managed viewer playback |
| Private AI Workspace | not built | scope to be read from the master prompt |
| Advanced speech and voice | not built | audio pool exists in the pool names only |
| Application adapter SDK | the adapter contract and manifests (blueprint section 12) | a packaged SDK and its review process |
| OpenAPI importer | not built | must produce reviewed, typed capabilities, never raw endpoints (invariant 5) |
| MCP server bridge | not built | downstream MCP servers behind the same authorization, egress and output gates; no token forwarding |

## Conditions carried over

Every item follows CLAUDE.md: playbook-first, owner approval for downloads, installs and model
starts, the one authorization path, the durable job lifecycle, explicit output schemas, and no
weakening of the private execution boundary. No real sensitive data before disk encryption and an
independent security review.
