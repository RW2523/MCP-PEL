# ADR-0015: Bounded multi-step workflows (P6.1)

Status: Accepted (2026-12-21).

## Decision

1. **Workflows are reviewed templates, not plans from a model.** TOML files in `workflows/`, one
   id and version per file, recorded by SHA-256 in every run. A model never names a tool.
2. **The validator refuses** duplicate or bad ids, unknown capabilities, more than 8 nodes or 4
   levels, cycles, dangling edges, references to undeclared inputs or non-dependencies, whole-value
   references whose type (from the source capability's output schema) does not fit the target's
   input schema (an array never fills a single value), fallbacks that would see data their primary
   did not, nested fallbacks, outputs from fallback-only nodes or unknown paths, and outputs whose
   static label is above L2. Invalid templates stop the gateway from starting; templates needing a
   capability this gateway does not offer are left out.
3. **Every node is authorized on its own.** The owner is re-resolved before each node (revocation
   and expiry apply mid-run, besides the worker's 5 s re-check). Gateway capabilities run through
   `GatewayService.call` (policy, release guard, ledger, receipt, audit). Adapter-backed
   capabilities get a child grant for that node only, issued from the parent's grant and re-checked
   against that capability's policy, verified before the handler runs, and audited.
4. **A denial is final.** Policy or release denials and lost authorization stop the workflow; a
   fallback runs only when a node is unavailable, its reservation cannot be had, or its model text
   is not grounded (every number must appear in its prompt's facts).
5. **Parallel branches respect reservations**: independent nodes run concurrently up to the
   template's limit, each holding its own memory reservation; when memory is short they wait.
6. **Labels and lineage propagate**: a node's output carries its capability's label (aggregate L1,
   excerpts L2) or the most restrictive label of its inputs. The result lists every node with its
   outcome, label, receipt id and document ids, and the fallbacks used.

## Consequences

- G06 met on this Spark: `department_brief` (compute_privately + search_documents + generate_text)
  ran end to end with the real Qwen4 in 91 s including a cold start, grounded, label L2, receipted.
- Workflows can use only capabilities with known output schemas; adding a template is a reviewed
  change, like a policy.
- Approval-gated side-effect steps (prepare → approve → commit) are not yet supported in templates;
  they arrive with the approval API (P6.3).
