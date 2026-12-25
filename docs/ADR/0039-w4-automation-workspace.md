# ADR-0039: W4 agents, coding and automation in the workspace

Status: Accepted (2026-12-24) for the workspace screens and the two self-service tools; **NOCA
is not decided yet** (owner decisions listed under Consequences). Requirements:
`docs/WORKSPACE_REQUIREMENTS.md` (W4), `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` (NOCA).

## Context

Everything W4 asks for, except NOCA, already exists behind MCP: agents and the coder
(ADR-0017, ADR-0023), reviewed workflows with previews (`validate_workflow`), schedules
(ADR-0025), approvals bound to exact digests (P6.3, ADR-0027), access requests (F1). What was
missing was a person's view of it in the workspace, plus two things a person could not ask about
at all: their own job history and their own approval requests. The coder architecture must stay
as it is.

## Decision

1. **Two read-only self-service tools** (Cedar `self_service_v1`), each answering about the
   caller only (tenant, user and agent matched in SQL):
   - `list_my_jobs`: the newest 50 jobs, filterable to active or finished: tool name (not the
     internal job name), state, times, attempts and a failure code if it is a safe code. Never
     a request or a result (results stay behind `get_job_result`, ADR-0032).
   - `list_my_approvals`: the newest 50 approval requests: kind (workflow, code change,
     notification, other), a subject only when it is a plain identifier (the workflow's name,
     the repository's name, `owner_chat`), state (pending, approved, denied, expired, used),
     times and uses. Never the inputs, the diff or a message's text.
2. **The workspace Automation screen** calls only allowlisted tools through the W3 relay:
   agents and the coder (`list_agents`, `run_agent`, `apply_code_change`), workflows
   (`list_workflows`, `validate_workflow`, `run_workflow`), schedules (`list_schedules`,
   `schedule_task`, `cancel_schedule`), history and approvals (`list_my_jobs`,
   `list_my_approvals`, `get_access_status`, `request_access`), plus the job tools.
3. **Approvals stay the owner's.** The screen shows requests and their state; nothing in the
   workspace approves anything (the owner uses `pelctl` or the console). When a call needs an
   approval, the relay returns `approval_required` with the person's own `review_id`, so the
   page can show which request to wait for.
4. **The coder is unchanged.** A proposed change is shown by its counts, digest and base commit;
   the diff itself opens in the managed viewer (data authority). "Apply" calls
   `apply_code_change`, which still needs an approval bound to the exact diff and creates only a
   local branch.
5. **Updates** are computed in the page from successive `list_my_jobs`, `list_my_approvals` and
   `get_access_status` answers (every 15 seconds while it is open), kept in the page's memory
   only: no new storage, no push channel.

## Consequences

- No new execution path, table or permission; the screens add nothing the same person could not
  already do over MCP.
- Updates appear only while the screen is open; a notification while it is closed would need
  the egress path (Telegram, ADR-0027) and is not added here.
- **NOCA (still to decide with the owner):** its `curl | sh` installer is not used (pinned assets
  instead); it brings OpenShell v0.1.4 beside MCP-PEL's v0.1.12; its target must be a separate
  machine or VM (Multipass needs a sudo install), isolated from the Spark's own workloads; its
  model route must be local (Qwen4 through its `local` provider), never the cloud default. Facts:
  `docs/references/APPLICATION_INTEGRATION_GUIDE.md` (NVIDIA NOCA).
