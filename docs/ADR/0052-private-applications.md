# ADR-0052: Calls to registered private applications

- Status: accepted (2026-12-31); no real application is registered yet
- Requirements: Stage 2 "invoke_private_api"; blueprint §10 ("registered endpoint/action ID, validated
  parameters, scoped credential; no arbitrary URL or forwarding bearer tokens")
- Related: ADR-0027 (egress), ADR-0042/0043 (OpenAPI importer, MCP bridge), ADR-0048 (approvals of one action)

## Context

A person may run their own application on the Spark, for example a customer list with an HTTP API, and
want MCP-PEL to use it. An HTTP client that takes an address from a caller would reach everything on
this computer: model servers, databases, the console.

## Decision

1. **One reviewed file per application** in `private_apis/<id>.toml`; empty by default, and off unless
   `PEL_ENABLE_PRIVATE_APIS` is set. A wrong file refuses the start. A caller names an application and an
   action; address, path, headers and credential never come from a caller or a model.
2. **Only `http://127.0.0.1:<port>`**, and never a port of MCP-PEL, a model server, Docker or K3s. Another
   computer would be egress and needs its own decision.
3. **Two locks on who may call:** the Cedar policy `private_apis_v1`, and the roles in the application's own
   file. People only; agents, plans, workflows and schedules cannot reach it.
4. **A GET may be a read and runs at once. Every other method is a write** and waits for the owner's approval
   of exactly that call: file digest, action, parameters and person. One approval is one call.
5. **A write is sent at most once.** When its answer is lost, the job ends as `api_unknown_outcome` instead of
   guessing, and cancelling does not cut off a write already on its way.
6. **Only the reviewed fields are kept.** Every other field of an answer is left out before the job stores
   anything, and the result says so (`fields_left_out`). An answer of an unexpected shape, or one that
   repeats the application's key, is not shown.
7. **The application's own key** stays in an owner-only file named `private_api_…` in the secrets folder. It is
   sent to that application only, on stdin to the step, never on a command line, in a log or in an approval.
   MCP-PEL's own tokens are never forwarded.
8. **Each call is one confined step** (`pel_core.sandbox.api_step`): no program, no files but its own folder,
   and one port. It follows no redirect and reads at most 200 KB.

## Consequences

- A search that an application offers only as POST needs an approval each time. That is strict on purpose.
- The approval shows the reviewed description and the exact parameters; what the application then does with
  them is the application's own behaviour, which the owner reviews when registering it.
- Answers are data from another program. A chat model that reads them may meet hostile text in them.
- Tested against a made-up application only (`tests/apitools.py`).
