# ADR-0033: F1 foundation completion and the essential capabilities

Status: Accepted (2026-12-24). Requirements: `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` sections 3
and 4; classification and progress: `docs/PRODUCT_ROADMAP.md`. Owner decisions (2026-12-24): F1
proceeds on branch `stage2-f1` while the Stage 1 Mac check waits; PDFs are read with the
system's poppler `pdftotext` inside a confined step; scanned pages with the local vision model.

## Context

Most of F1's foundation already exists and is verified (roadmap section 2). What is missing: one
emergency stop, binary document ingestion, a lineage store and view, and twelve self-service
capabilities that today exist only inside the gateway, the console or `pelctl`.

## Decisions

### Common rules for every new tool

1. Every tool is an ordinary registered capability on `GatewayService._dispatch`: Cedar decides
   who sees and calls it (a policy file per family), the output is validated against a closed
   schema, and each call is audited. No second path, no admin function over MCP.
2. Each answers only about the caller: their tenant, their grant, their receipts, their requests,
   the tools they may already use. Something that exists but is not the caller's is reported as
   not found, exactly like something that does not exist.
3. Machine facts are rounded or bucketed (`ready`, `cold`, `unavailable`; `idle`, `busy`,
   `full`); nothing names another person, a prompt, a path, a host or a secret.

### The essential capabilities

| Tool | What it returns | Source reused |
|---|---|---|
| `get_my_permissions` | who the gateway resolved the caller to (roles, tenant, device enrolled, purpose, grant expiry, agent delegation) and the tools they may use now, each read-only or write | `TrustedContext`, `GatewayService._permitted` |
| `get_disclosure_status` | for each release the caller may receive: the cohort floor, the per-grant budget and how much of it this grant has used, the yes/no limit per cohort | the policy's output contract, `pel.disclosure_events` (own grant only; tenant-wide counts are never shown) |
| `verify_receipt` | whether a receipt's signature, form and key verify, and (if the response is passed) whether the response matches its signed digest; plus the receipt's non-personal fields | `pel_core.receipts.verify_receipt`; only receipts issued to the caller's user and tenant |
| `list_models` | the local models behind the tools the caller may use: id, application, kind, licence, support label | adapter manifests, the Ollama model lock, the reviewed vLLM profiles |
| `get_model_status` | one such model's outlook (`ready`, `cold`, `unavailable` and a reason code) | `LifecycleManager.outlook` |
| `get_system_status` | an overall state, the caller's tools grouped by readiness, pool load buckets, GPU hot or not, and whether an emergency stop is in force | E7 `Forecast`, the emergency state |
| `validate_workflow` | whether a template exists for the caller, its arguments validate, every step's tool is permitted to them now, its applications can run; problems as codes | the template loader and validator, `GatewayService.permits`, `Forecast.feasible_now` |
| `preview_execution` | for one tool or workflow and its arguments: whether it would be permitted, its side effect, the approvals it needs, its release format and label, a resource estimate. Runs nothing | the same checks a call makes, without the handler |
| `request_access` | records a pending request for a purpose and tools, with a short reason | new `pel.access_requests` (migration 0024) |
| `get_access_status` | the caller's own requests and their state | the same rows |
| `generate_embeddings` | vectors for text the caller sends (at most 16 strings, 2,000 characters each), as a job in the documents pool | the confined Ollama embedding step |
| `analyze_document` | a stored PDF, Word, Excel, PowerPoint or scanned image: its structure (pages, sheets, headings, tables, words) and, for labels up to L2, its text | confined extractors (below) |

- **Previews run nothing.** `preview_execution` and `validate_workflow` never call a handler,
  start an application or write anything but their audit record. A preview is not an approval:
  the real call is authorized again from the start (the requirement's "approved plans must be
  revalidated").
- **Embeddings.** Vectors are returned only for text the caller sent in the same request: the
  host already has that text. Vectors of anything stored on the Spark never leave; documents are
  embedded only into the caller's own index (`index_document`), as today.
- **Access requests.** A request grants nothing. The owner decides with `pelctl`
  (`list-access-requests`, `approve-access-request`, which issues the grant through the existing
  `issue-grant` path, and `deny-access-request`); the console only lists them, as grants stay
  issued by the owner alone. At most five pending requests per person; a request expires after
  seven days.

### Emergency stop

- Requested from the console (operator command `emergency_stop`) or with `pelctl emergency-stop`;
  carried out by the gateway's command runner, never by the console.
- It sets the stop in `pel.emergency_state` (migration 0025), cancels every queued and running job
  (running steps get SIGTERM, the grace period, then kill), pauses every schedule, and stops every
  MCP-PEL model application through the lifecycle manager. EchoMind and NVIDIA services are never
  touched.
- While it is in force, the database refuses to let a worker claim a job, schedules do not fire,
  and the gateway refuses every tool call except `get_system_status`, `get_my_permissions`,
  `get_job_status` and `list_capabilities` (`POLICY_DENIED`, reason `emergency_stop`).
- Only the owner lifts it: `pelctl resume` (recorded with who and when). The console cannot.

### Multi-format ingestion

- `store_artifact` accepts PDF, DOCX, XLSX and PNG/JPEG scans besides today's types. Each is
  checked structurally on upload and never parsed by the gateway: PDF by its header, trailer and
  size; DOCX and XLSX as zips with the same bomb and path checks as PowerPoint.
- Parsing happens only in confined processes:
  - PDF: poppler `pdftotext` (the DGX OS package, owner decision) in an MCP-PEL confined step with
    no network, a read-only file view, CPU, memory, process and time caps;
  - DOCX and XLSX: the standard library's zip and XML readers in the confined sandbox, like
    PowerPoint; external entities and DTDs are refused;
  - scans: the local vision model with a fixed transcription prompt; the result says
    `model_read` and keeps the page's label.
- `index_document` accepts the same formats through the same extractors.

### Lineage

- A lineage edge is recorded when a job finishes: which artifacts and documents it read, which
  artifacts it wrote, which receipt it produced, with the labels at that time (new
  `pel.lineage_edges`, migration 0026). Ids and labels only, never content.
- The console shows a tenant-scoped lineage view for an artifact, job or receipt. Over MCP,
  `get_job_status` gains nothing; a person-facing lineage view belongs to the workspace (W2).

## Consequences

- Twelve new tools; the tool reference and console catalog are regenerated from
  `pel_core.catalog`, and each tool family gets a Cedar policy file.
- Three migrations (0024 to 0026). The emergency stop adds one database check to every job claim.
- Poppler becomes a runtime dependency on the host (present on DGX OS); `pdftotext` missing means
  PDFs are refused, never parsed another way.
- Vision-model transcription can misread; results say so and are never treated as exact text.

## Correction (2026-12-31)

Excel sheets and PowerPoint slides are found through the file's own relations, not by their file numbers: from ten sheets
on, or after a reorder, sheets had each other's names. A sheet that cannot be read is named as not read. The confined step
may also answer with as many bytes as the reviewed text limit needs, so long text in a non-Latin script is read too.
