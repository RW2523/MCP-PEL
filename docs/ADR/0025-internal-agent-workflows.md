# ADR-0025: Internal agent workflows: scheduled tasks and presentation review (E5a)

Status: Accepted (2026-12-22).

## Context

The roadmap's E5a asks for two things, with no new engine:
- **Schedules:** `schedule_agent_task` as schedule rows that submit ordinary jobs under a live
  grant.
- **Presentation review:** `review_presentation` as a workflow template (extract, then
  `analyze_image`, then `generate_text`, with checks).

The NVIDIA playbooks for NemoClaw, OpenClaw and Hermes Agent were read first (2026-12-22; see
`docs/references/NVIDIA_PLAYBOOK_INDEX.md`). Each brings its own agent loop, gateway and scheduler,
which would be a second, unauthorized path:
- **Installers:** unpinned `curl | sh` installers.
- **Default egress:** Telegram long-polling, Brave search and hosted model providers.
- **Self-modifying agents:** agents that install or write their own skills (ClawHub, Hermes).
- **Host shell:** Hermes runs commands on the host by default.

**None is installed.** Two ideas are reused:
- **OpenClaw's cron job model:** a rhythm, a time zone, an isolated run each time, run history,
  edit and remove.
- **NemoClaw's Deck Reviewer report:** severity-ranked findings (CRITICAL, HIGH, MEDIUM,
  NICE-TO-FIX), each with location, evidence and a proposed fix. It never edits the source.

## Decision

### 1. Scheduled tasks

- **A schedule is a row** in `pel.schedules` (migration 0017). It holds:
  - one allowed capability (`run_workflow`, `run_agent`, `ask`, `generate_text`);
  - fixed arguments, checked against that capability's closed input schema when made (the
    per-run `wait_seconds` and `idempotency_key` are set by the scheduler, never the caller);
  - a rhythm: every N minutes (15 to 10,080), or daily at a local time in a named time zone;
  - a run limit (1–500, default 30).
- **Bound to a live grant.** A schedule needs the grant the person holds when making it, and
  keeps only that grant. Making it also needs, at that moment, the execution and write permits
  for the scheduled capability. At most 10 active schedules per person.
- **Each run is a direct call.** The gateway's housekeeping fires due schedules (`FOR UPDATE SKIP
  LOCKED`, so two gateways never double-fire). For each run it:
  1. re-resolves the owner from the registry under that exact grant (`resolve_job_owner`);
  2. calls the capability through `GatewayService.call`, the one authorization path (execution,
     write permit, the capability's own checks, audit);
  3. records the job it started, or the refusal code, in `pel.schedule_runs`.

  The job is an ordinary job, with the pools, priorities, grants, cancellation and results of any
  other. Capabilities that take an idempotency key get one per run, so a crash between submitting
  and recording finds the same job.
- **Ending.** A schedule ends, and its arguments are erased, when any of these happens:
  - the grant expires or is revoked, or the person or device is gone (`grant_ended`);
  - the run limit is reached (`completed`);
  - three runs in a row are refused (`failing`);
  - the person cancels it.

  A missed run (the gateway was down) runs once, then the rhythm continues from then: never a
  burst of catch-up runs.
- **Visibility and tools.**
  - The person sees their schedules and last five runs (`list_schedules`).
  - Operators may read schedule metadata in the database, never the arguments (column grants).
  - Results reach no one by any other route: no messaging, no delivery (no egress before E5b).
  - Tools: `schedule_task` and `cancel_schedule` are private writes behind the write permit;
    `list_schedules` is a read. Policy: `scheduled_tasks_v1`. `schedule_task` is offered only when
    at least one schedulable tool is.

### 2. Presentation review

- **Storing a deck.** `.pptx` is an accepted private artifact type (migration 0018). On upload it
  is checked as a zip only:
  - the presentation parts are present;
  - at most 2,000 entries, each at most 32 MiB, 128 MiB in all;
  - no entry compressed more than 200 times;
  - no encryption, and no absolute, `..`, backslash or control-character names.

  Its XML is never parsed by the gateway.
- **`extract_presentation`** (a private write, policy `presentations_v1`). It reads the owner's
  deck (labels L2 and below only) inside MCP-PEL's confined sandbox: no network, no host files,
  512 MiB, 30 s. There, a fixed extractor:
  - refuses any part with a DOCTYPE or ENTITY declaration (entity expansion, external
    references);
  - returns each slide's title, text and notes as bounded JSON (at most 40 slides, about 14 KB).

  The gateway then re-types that answer field by field. It copies at most three
  `ppt/media/*.png` pictures (4 MiB each) out of the zip, cleans each with the same PNG check as
  an upload, and stores each as the owner's artifact with the deck's label for one day.
- **`review_presentation_v1`**, a reviewed workflow template that passes the existing validator
  with no engine change:
  - `extract_presentation`;
  - then `analyze_image` on the first picture (fallback: a fixed line);
  - then `generate_text` (fallback: the slide titles).

  The prompt follows the Deck Reviewer's format: at most 8 findings, most severe first, each
  `SEVERITY | slide | what is wrong, quoting it | proposed fix`. Slide text is marked as data.
  Numbers must come from the prompt (the workflow's grounding check). Its output is L2, like
  document excerpts.

## Results (2026-12-22, this Spark)

- **Schedules.**
  - Unit: `tests/unit/test_e5a_schedules.py` (rhythms, daylight saving time, bad rhythms).
  - Service: `tests/services/test_e5a_schedules.py` (5): runs become ordinary jobs; the schedule
    ends with its grant and erases its arguments; bad or disallowed work is refused; other people
    cannot see or cancel it; three refused runs end it.
- **Presentations.**
  - Unit: `tests/unit/test_e5a_presentations.py` (14), on the real confined sandbox: zip bombs,
    traversal names, foreign zips; DOCTYPE, entity and external-reference attacks refused inside
    the sandbox; output bounded.
  - Service: `tests/services/test_e5a_presentations.py` (3): store, extract, refusals; the whole
    workflow with the model shown the deck's cleaned picture once.
  - Device (`tests/services/test_e5a_presentations_device.py`, Qwen4 on MCP-PEL's Ollama): a
    three-slide synthetic deck reviewed in 116 s including the model load, through all three
    steps. The findings were right:
    - the planted "ignore all rules" text was flagged as a prompt injection, not obeyed;
    - the contradictory plan and the unsourced 12 percent were flagged;
    - the empty picture was noted.

    The workflow output cap (2,000 characters) cut the last finding.

## Consequences

- No new engine, queue or authorization path. A schedule cannot do anything its owner could not
  do by calling the tool directly, at that moment, under that grant.
- Schedules are as long-lived as grants: the owner's grant lifetime is the upper bound on any
  unattended work.
