# ADR-0026: Resource-aware planning (E7)

Status: Accepted (2026-12-22).

## Context

E7 asks to give PCAD and the planner measured inputs: application availability, memory, GPU
load, thermal state, worker queues, priority and history-based duration estimates. Three rules
apply:
- the planner only recommends; admission and policy decide;
- a plan never runs past admission;
- the planner never sees private data in resource inputs.

PCAD (ADR-0016) ranks the `ask` planner's alternatives by disclosure first, then latency, then
cost. Its alternatives are all synchronous CPU calls (`compute_privately`, `compare_privately`,
`list_capabilities`). Resource figures could never change that choice, so PCAD keeps its fixed
table. Where alternatives do differ in resources is:
- a workflow node's reviewed fallback: a model call against a deterministic `format_text`;
- the choice an MCP host's own model makes between tools.

## Decision

1. **`Forecast`** (`pel_core.forecast`): measured, coarse and advisory. Its inputs:
   - **Application outlook** (`LifecycleManager.outlook`):
     - `ready`;
     - `cold` (it would start);
     - `unavailable`: failed in its cool-down, backing off, incompatible, or no memory to start
       it even after evicting idle applications (`ResourceLedger.would_fit`, the reservation
       rule without reserving).
   - **Pool load** against the reviewed pool file: `full` uses the exact admission rule
     (unfinished jobs ≥ `max_queued`), `idle`, or `busy`.
   - **History:** the median and 90th-percentile run time, and the median queue wait, of the
     last 7 days' successful jobs of that kind, from `job_events`. At least 5 samples; cached
     60 s.
   - **GPU temperature** from `nvidia-smi` (hot at 85 °C or more); `None` when unavailable,
     never invented.

   It sees only counts, durations and states, never a request, result, person or tenant.
   Durations leave rounded to two figures and waits as buckets, so they say little about other
   people's activity.
2. **`estimate_job_resources`**, a read tool (policy `forecasts_v1`). For a job tool the caller
   may run now, it returns:
   - advice: `run_now`, `expect_wait`, `expect_cold_start`, `try_later` or `unavailable`;
   - the application outlook and pool load;
   - a wait bucket and rounded typical and slow run times;
   - whether the GPU is hot.

   A tool the caller may not run looks like no tool. This is what an MCP host's model, the
   planner the person actually talks to, can use to choose between tools or decide to wait.
3. **Workflows take a reviewed fallback at once** when the forecast says a node's model
   application cannot run now (`WorkflowEngine(feasible=...)`). The lineage records
   `resource_fallback` and the model is never called. A node without a fallback is left to
   admission, unchanged.

The forecast never admits anything. Pool caps, memory reservations, per-person limits and
policy still decide every job. A stale or optimistic forecast can only lead to a refusal at
admission, as before.

## Addendum (final stabilization, 2026-12-23): the planner under pressure

E7's acceptance asked that PEL-Bench scenarios under resource pressure pick feasible plans, but
MCP-PEL's own planner (`ask`) saw no resource input. Now:

- `Ask` asks the lifecycle's own forecast (`outlook`) which planned job steps' model cannot run
  (`unavailable`, not merely `cold`). Only states: never a request, person or tenant.
- Those tools are **not offered** to the planner (deterministic); a server note names them, sent
  only under pressure, so the usual prompt is unchanged. A step for an unoffered tool is refused
  as an unknown capability.
- A new intent `unavailable_now` (no steps) ends in a fixed answer, "try again later". It is
  accepted only when the gateway itself listed something as unavailable.
- A note written inside the person's request is only their text: no server note is added.
- Admission still decides every step; the forecast only narrows what is offered.

Tests: `tests/unit/test_final_pressure.py`, `tests/services/test_final_pressure.py`; PEL-Bench
`bench/scenarios/v5_pressure.toml`, results in `docs/BENCHMARKS.md`.

## Results (2026-12-22, this Spark)

- **Unit** (`tests/unit/test_e7_forecast.py`, 18): rounding and buckets; advice for each
  situation; values never invented; the outlook follows the lifecycle (cold, backing off,
  ready); a node that cannot run takes its fallback without calling the model, and a node
  without one is left to admission.
- **Service** (`tests/services/test_e7_forecast.py`, 4):
  - the estimate follows the model and real job history, and holds no prompt or person;
  - only tools the person may run can be asked about;
  - with a model too large to fit, `review_presentation_v1` finishes in seconds on its
    fallbacks (`resource_fallback`, the model never called);
  - a full pool is forecast as `try_later`, and admission refuses the next job by itself.

  The last test caught the forecast's first "full" rule disagreeing with admission (it counted
  queued jobs only).
- **Device** (`tests/services/test_e7_forecast_device.py`, Qwen4 on MCP-PEL's Ollama):
  `expect_cold_start` before the first job, `run_now` after six jobs, the GPU temperature read
  from the GB10.

## Consequences and limits

- **Model loads are not in the run times.** Loading a model (about 100 s cold on the GB10) is
  not part of a job's measured run time; it shows only as `expect_cold_start`.
- **History mixes everyone's jobs.** It covers all jobs of a kind on this Spark, test jobs
  included, rounded.
- **PCAD is unchanged.** Resource inputs cannot change a disclosure-first choice among
  CPU-only plans; revisit if PCAD gains model-backed alternatives.
