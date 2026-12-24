# ADR-0032: Final security and reliability remediation

Status: Accepted (2026-12-23, owner: "fix all identified defects before starting the next major
development phases"). Found by the end-to-end code read of 2026-12-23
(`docs/EXTENDED_ACCEPTANCE_REPORT.md` section 12). Every change has a test that fails on the code
before it.

## Context

The read found defects that no test caught: stored results outlived revocation, a workflow could
send a message without Cedar, one console view crossed tenants, the console's database role could
undo a revocation, L3 text reached the embedding model, and several job-runtime gaps (cancel,
deadlines, replay, missing caps, crash leftovers, OpenShell cancel).

## Decisions

### Security

1. **Stored results are re-authorized when they leave (S1).** `get_job_result` releases a result
   only under the live grant the job ran under, and only while the caller is still permitted the
   job's tool and every tool whose output the result carries (an ask's steps, a workflow's nodes,
   an agent's calls). `GatewayService.permits` is the one check (the same execution and effect
   decisions as a call); `JobTools` refuses everything until the service binds it. A new grant does
   not reopen a result made under an old one: that would be a new release.
2. **An approval is not authority (S2).** The workflow notify step and the notification job ask
   `GatewayService.permits` at the moment they send. Withdrawing the permit stops even a standing
   approval.
3. **Every console view is tenant-scoped (S3).** The incident list and its alert show the
   operator's tenant and the machine's own incidents (no tenant). `/metrics` stays machine-wide
   counts that name no tenant.
4. **A revocation is final (S4).** Migration 0023: a trigger refuses any change to a set
   `revoked_at` of a grant or device unless the session is `pel_migrator` (the owner's `pelctl`
   role). The console still revokes; it can no longer re-issue.
5. **No L3+ text reaches any model (S5).** `index_document` refuses L3+ artifacts before the
   embedding model sees them; ADR-0013 is amended. The threat model was right; the code was not.

### Reliability

6. **Cancel undoes the work (R1).** A cancelled confined step gets SIGTERM and 10 s
   (`CANCEL_GRACE_SECONDS`) to run its adapter's own cancel, then the group is killed. ComfyUI
   removes only its own prompt, so unrelated work is not interrupted.
7. **Deadlines are per capability and reviewed (R2).** `deadline_seconds` is required for every
   job capability in `pools/worker_pools_v1.toml` (agents 40 min, workflows 30, ask, text,
   documents and vision 20, images 15, code changes and notifications 5). No caller can set one.
   The gateway refuses a pool file whose `run_agent` deadline is shorter than the longest agent
   profile plus a 5-minute cold start, or whose `vision_session` deadline cannot hold a 10-minute
   session.
8. **Uncertain work is not replayed (R3).** After a lost worker, only capabilities marked
   `replay_after_worker_loss` (text generation, search, cited answers, image analysis, the mock
   task: no durable effect) are re-run. `ask`, workflows, agents, indexing and image generation fail
   as `worker_lost`: an earlier attempt may already have released values, stored files or sent a
   message. Jobs with side effects already had one attempt. Durable checkpoints are not needed for
   this: nothing uncertain is ever resumed.
9. **No caps, no step (R4).** Real mode refuses `PEL_ISOLATE_ADAPTER_STEPS=false`; the gateway
   refuses to start without systemd user scopes when steps are confined; a step without its scope
   refuses to run (`isolation_unavailable`). Only tests on a machine without scopes pass
   `require_limits=False`.
10. **Crashes leave nothing (R5).** Each confined process (model steps, the executor, agent
    compute) sets `PR_SET_PDEATHSIG` and refuses to run if its gateway is already gone. A gateway
    that takes application control (one per Spark) ends leftover step processes of this user,
    removes leftover scratch folders and releases job reservations before its workers start
    (`pel_core.sandbox.cleanup`). Without control it touches nothing.
11. **OpenShell cancels mid-run (R6).** `sandbox exec` runs as a watched process; a cancel stops
    the client and the sandbox is deleted, ending the computation (device-tested on 0.1.12).

### Smaller

12. **HR record views name their department** in the audit event (`AuditEvent.resource`, an
    identifier: never free text, never a person).
13. **A deck is viewed as its slide text** in the managed viewer, through the same confined
    extractor; no picture is stored and the file never leaves.

## Consequences

- People re-run uncertain work themselves after a crash; nothing is repeated silently.
- A Spark without systemd user scopes cannot run model steps until it has them.
- Previously indexed L3 documents stay indexed (cited without text) until deleted.
- Not changed: the role re-check inside the release window, external anchoring of the audit log
  (audit D7) and the per-field budget lock (audit D4) stay open, as recorded in LIMITATIONS and
  the audit.
