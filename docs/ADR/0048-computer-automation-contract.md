# ADR-0048: Computer automation: contract, targets and action approvals (NOCA step N1)

Status: accepted for step N1 (owner: "Yes, start N1", 2026-12-29). Service-tested with a **simulated**
target. NOCA itself is not installed, and nothing here controls a real computer.

## Context

NOCA is mandatory (`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 9) and waits for a target, downloads
and a local vision model with tool calls (`docs/NOCA_PLAN.md`). The rules around it do not: which computers,
which actions, who approves what, and what comes back. They are built first, so that NOCA is later fitted into
them and not the other way round.

## Decision

1. **A target is a reviewed file**, `automation/targets/<id>.toml`: its controller, exact sites, the effects
   allowed without asking, the effects that need an approval, its label (at most L2) and its limits. A caller
   names a target id and never an address. A broken file stops the gateway.
2. **Effects, not clicks, are judged.** Every proposed action is mapped to one effect: `open`, `read`, `type`,
   `screenshot`, `navigate`, `submit`, `send`, `delete`, `download`, `upload`, `command` or `unknown`. A click has the
   effect the *controller* reports for that element; the agent's own description of it is never used. What is
   not known to be harmless is `unknown`.
3. **Only the first five can be allowed in advance**; the loader refuses a file that says otherwise. `submit`,
   `send`, `delete`, `download`, `upload` and `unknown` can only be put to a person. `command` cannot be enabled at all.
   An effect the file does not name is refused.
4. **Two layers of approval**, both decided by the owner (`pelctl` or the console, never on the phone):
   - *starting*: bound to the owner, the target file's digest, the exact task text and the time limit;
   - *each consequential action*: bound to the job, the step, the effect, the page, the element, the form's exact
     values and a digest of the page. The controller must find the page unchanged when it acts, so an approval
     for one page cannot be spent on another.
5. **The agent and the page are untrusted.** An action must fit a closed schema. Page text reaches the agent as
   data. A final answer is kept only if each number in it was in the task or on a page the session read.
   After three refused actions the session ends.
6. **The site is checked before and after every action** (https, exact host, no user info, default port). A
   session that lands elsewhere ends at once.
7. **Authority is asked again before every step** and while waiting: the person's grant, the tool's policy, the
   cancel flag and the emergency stop. A person starts their own session; an agent, a workflow, the planner and a
   schedule cannot.
8. **Screenshots are private files** of the person (the target's label, one hour), opened in the managed viewer
   only. They are never in a tool result; the result has their ids.
9. **One session at a time**, as a durable job in its own `automation` pool, never re-run after a lost worker. The
   target is reset at the end of every session, however it ends.
10. **Tools:** `list_automation_targets`, `execute_browser_task`, `get_computer_session` and
    `stop_computer_session`; the final result also through `get_job_result`. `create_computer_session` is part of
    `execute_browser_task`, because a session without a task would be an open remote control.
    `execute_computer_task` (the desktop) comes with the first desktop target; until then it would be a tool that
    can only refuse.
11. **Off by default** (`PEL_ENABLE_AUTOMATION`). Every session and result carries `simulated`.

## The simulated target

`pel_core.automation.synthetic` is a small, fixed expenses site and a scripted agent. It has no browser, no network
and **no AI model**: the agent follows a script chosen by words in the task. It exists to test the rules, so one
script obeys instructions planted in a page, as a fooled agent would.

It runs inside the gateway process because there is nothing to confine: no program, file or connection. NOCA's
adapter in step N2 must be a confined step like every other application (ADR-0029).

## Consequences

- The loader accepts only `controller = "synthetic"`. A real controller is a reviewed code change.
- `execute_browser_task` is declared a private write, which is true of a simulated target. **On a real target it
  is an external effect**, and today only `send_agent_notification` may be one (ADR-0027). Widening that list is the
  owner's decision in step N3.
- NOCA asks only for the tool calls it considers consequential. Step N2 must show that *every* action reaches
  this contract; if some do not, NOCA's controllers must sit behind MCP-PEL and not behind NOCA.
- A waiting session holds the pool's only slot, at most for the target's approval time.

## Not chosen

- *A database table for live progress:* the job, its result, the approvals and the audit log already record the
  session; live progress stays in memory, as for live vision (ADR-0024).
- *Approving a whole task in advance* (NOCA's `--approve-tools`): the person would approve actions nobody has seen.
