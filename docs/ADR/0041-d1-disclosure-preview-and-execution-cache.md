# ADR-0041: D1 disclosure preview and policy-scoped execution cache

Status: Accepted (owner decisions, 2026-12-26). Requirements:
`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 16 ("Privacy disclosure preview",
"Policy-scoped execution cache").

## Context

`preview_execution` (F1, ADR-0033) told a person whether a call was permitted and what it would
change, but not what could leave the Spark. Every identical request ran again once the first
had finished (the job store reuses only an unfinished identical job), so repeated questions spent
GPU time, which matters more since the Spark overheats under sustained load.

The owner chose (2026-12-26):

- **preview: policy only.** It never looks at data, so it cannot be used to probe (for example,
  to learn that a group is too small), and it costs nothing in the release ledger;
- **cache: same person, re-checked.** Reuse only for the same tenant, person and grant with the
  same data, model and policy versions; every hit still passes authorization, the release
  guard and the ledger.

## Decision

1. **`preview_execution` 0.2.0** adds `disclosure`, computed from the tool definition alone:
   the output's top-level fields and, for a job tool, its result's fields; the output label
   (fixed labels from `OUTPUT_LABELS`, otherwise "inherits_inputs"); the destinations (always
   the caller; the managed viewer when the result carries an artifact handle; outside the Spark
   when the tool is open-world, ADR-0027); and whether the cumulative release ledger records it
   (`compute_privately` and `compare_privately`, the only handlers that commit). A tool the
   caller may not use still previews like one that does not exist.
2. **Execution cache** in the job store (`pel_core.jobs.cache`, migration 0032):
   - a reviewed `reuse_seconds` per capability in `pools/worker_pools_v1.toml`, allowed only for
     replayable work without durable effects; set to 3600 for `generate_text`,
     `answer_from_documents`, `answer_from_graph`, `search_documents`, `analyze_image`,
     `analyze_document` and `generate_embeddings`. Never for `ask`, workflows, agents, writes,
     generated media, notifications, code changes or benchmarks;
   - the key is a SHA-256 over the capability, the request digest, tenant, person, agent,
     delegation parent, grant, roles, sponsor roles, purpose, recipient profile, policy
     version, the model epoch (pinned models, profiles, manifests, measured backend choice,
     reviewed templates) and the tenant's data epoch (documents, graphs and files added,
     deleted or quarantined). No grant, no key;
   - a hit needs a succeeded job with the same key in the window, its result not erased, and no
     emergency stop. It creates a new job for the caller, already finished with that result
     (`reused_from`, event `reused`, lineage recorded), without admission (nothing runs);
   - the result leaves only through `get_job_result`, which checks the live grant, the caller's
     permissions and the output schema (ADR-0032), as for any job;
   - `PEL_EXECUTION_CACHE` (default on) turns it off.

## Consequences

- No new tool. `preview_execution`'s output schema changed with its result (version 0.2.0).
- The cache never crosses people, grants, roles or purposes; a tenant-wide data change
  invalidates every key of the tenant (conservative: fewer hits, never a stale one).
- The data epoch summarises rows, not content: a stored file's bytes never change in place
  (new content is a new handle), so this is sufficient for what MCP-PEL stores today.
- Jobs whose release goes through the ledger are synchronous tools, not jobs, so the cache never
  skips a ledger entry.
