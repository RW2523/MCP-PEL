# ADR-0058: More tools for the Auto planner

- Status: accepted (2026-12-31); built and tested with a scripted model, **switched off** until the real model is measured
- Requirements: Stage 2 section 6 (Auto); owner request of 2026-12-31
- Related: ADR-0012 (`ask`), ADR-0016 (approvals), ADR-0026 (forecast)

## Context

Auto could plan private figures, documents, text and pictures. Graphs, summaries, video, sound, agents and workflows could
only be used by name. The planner's instructions may change only with a run of PEL-Bench on the real model, and GPU work
is paused.

## Decision

1. **Two scopes in code** (`pel_core.planner.scope`). `MEASURED` is exactly what PEL-Bench ran; a test pins its
   instructions and answer schema by digest. `EXTENDED` adds the rest. `PEL_PLANNER_EXTENDED` selects it (default off).
2. **The planner still has no authority.** It is shown only tools the person can see, and every step is an ordinary
   gateway call as that person: role, grant, scope, label, limits, approval, audit.
3. **Long work is started, not awaited.** Summaries, comparisons, video, sound, agents and workflows become the person's own
   jobs, in their own pools with their own limits. The answer names them. This job neither holds a second model nor
   waits for its own pool. At most two per question; the same work is never started twice.
4. **An approval is asked for, never given.** Where a tool needs the owner, the answer carries the request id and nothing
   has started. That is not a failure, so the planner does not look for a way round it.
5. **An id must stand in the request.** A document, file or collection id that the person did not write, or that is not the
   id of one of their own collections named in the request, makes the whole plan invalid. The model cannot invent one or
   take it from a document.
6. **Never in either scope:** tools that delete, send, apply, schedule, cancel or call a private application, live sessions,
   and `ask` itself.
7. If the tool's model cannot run now, the forecast says so before anything is planned.

## Consequences

- PEL-Bench has its own folder for this scope (`bench/scenarios_extended`, 19 scenarios with security cases), so the
  measured results stay comparable. **It has not run with the real model.** The setting stays off until it has passed.
- A chat answer shows started work and fetches its result only when the person asks.

## Verification

`tests/unit/test_r3_planner_scope.py`, `tests/services/test_r3_planner_extended.py`, browser test "work an answer started
is followed on request…".
