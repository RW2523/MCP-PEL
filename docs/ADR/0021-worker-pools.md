# ADR-0021: Worker pools on the existing job system (E2)

Status: Accepted (2026-12-21), extended phase E2 (`docs/EXTENDED_ROADMAP.md`).

## Context

All durable jobs share one queue (`pel.jobs`) and, until now, a fixed number of identical
workers (`PEL_WORKER_COUNT`, default 2). Every worker can claim every capability. Claiming is
fair between people (whoever had the fewest starts in 10 minutes goes first), then oldest first.
This has three weaknesses:
- A slow kind of work, such as an agent run or an image, can occupy every worker while short
  text questions wait.
- There is no way to keep GPU-heavy work to one job at a time while letting CPU work proceed.
- Nothing says which work is more urgent.

The extended requirements (section 6) ask for worker pools, priorities, concurrency caps,
backpressure, and checkpoints for long jobs. The roadmap fixes two constraints: **one job
lifecycle** (extend `pel.jobs`; no second queue) and **one authorization path** (the gateway's).

## Decision

1. **Pools and priorities are server configuration, never caller input.** A reviewed file,
   `pools/worker_pools_v1.toml`, maps each job capability to one pool and a base priority
   (0–9). It also gives each pool a worker count, a running cap and a queued cap. The pool and
   priority are stamped on the job at submit (migration 0015). A caller who could choose either
   could jump the queue or starve others, so the tool schemas do not offer them. Loading refuses
   a file that:
   - names an unknown pool;
   - leaves a job capability unmapped;
   - has a cap below its worker count.

   Pools follow the roadmap names: llm, embeddings, ocr, vision, audio, video, analytics,
   training, agent, simulation, cpu. A pool with no capability (for example audio) gets no
   workers.
2. **Claiming order: priority, then fairness, then age.** Effective priority is the base priority
   plus one for every `aging_seconds` the job has waited, capped at 9. A low-priority job
   therefore cannot starve: it rises to the top in bounded time. Fairness between people and
   then age break ties, as before.
3. **Dedicated workers per pool, and a cap that holds.** The gateway starts `workers` threads for
   each pool. Each thread claims only its own pool's capabilities. A claim also takes a per-pool
   advisory lock and counts the pool's running jobs, so the pool never runs more than
   `max_running`. That holds even with recovered leases or a second gateway process.
4. **Backpressure at submit.** A pool with `max_queued` unfinished jobs refuses new ones. The
   caller sees the existing `RESOURCE_QUEUED` code (`JobRefused("pool_full")`), on top of the
   per-person and per-tenant limits.
5. **Memory before claim.** A pool may declare `min_free_mib`. Its workers do not claim while
   `MemAvailable` minus the headroom is below that figure, so they never pick up work the
   lifecycle would only have to defer. The memory reservations (P3.6) stay the
   authority on starting applications.
6. **Checkpoints.** A handler that supports them may save a small JSON checkpoint (at most 64 KiB)
   while it holds the lease; a stale lease cannot write one. A later attempt receives it and can
   resume. The checkpoint is erased with the job's payload at retention. Jobs with side effects
   keep their single attempt, so a checkpoint never causes a second side effect.
7. **Nothing else changes.** Revocation and grant re-checks, leases, fencing, deferral,
   cancellation, retention and the audit trail apply to every pool, because there is still one
   job lifecycle.

## Consequences

- A long agent or image job no longer blocks text questions; GPU pools can be held to one
  running job each.
- `PEL_WORKER_COUNT` is replaced by per-pool worker counts in a reviewed file. Changing them is a
  policy change, with the same review as any other.
- Composite jobs (`run_workflow` in the analytics pool, `run_agent` in the agent pool) run their
  steps inline, as before. Their model steps therefore do not count against the llm pool's cap.
  The application lifecycle (leases) and the memory reservations still govern the shared model
  server, so the GPU is never over-committed. At most one workflow and one agent run beside one
  llm job.
- Checkpoints are a hook: no shipped handler saves one yet. The first users would be long agent
  runs and document indexing.
- More worker threads poll the database. Idle polling is 0.5 s per worker; measured in
  `docs/BENCHMARKS.md`.
