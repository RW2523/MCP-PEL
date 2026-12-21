# ADR-0019: Write authority is checked on its own (stabilization R05)

Status: Accepted (2026-12-21), at the owner's request to fix "missing change authorization for
write operations".

## Context

Blueprint section 6.2 asks for read, aggregate, generate, update, delete and similar actions to be
distinct, with finer scopes for anything that changes state. The policy engine always had an
`authorize_effect` check, but the policy loader refused any permit for it ("effects cannot be
permitted in this phase") and the gateway never called it. Tools that create, change or delete
private state were therefore authorized only by `allow_execution`: anyone who could run
`delete_artifact` could delete, with no separate write grant to withhold or revoke.

## Decision

1. **Every capability declares its side-effect class** (it already did): `none` or
   `private_write`. `external_effect` and `admin` exist in the schema, but no capability uses them,
   and the gateway refuses them outright.
2. **A `private_write` capability needs two permits**: execution and effect. The gateway checks
   both in one place (`GatewayService._dispatch`). Discovery lists a write tool only if both
   allow it.
3. **Every job attempt re-checks write authority.** `GrantIssuer.issue` requires
   `authorize_effect` for the job's public capability, as well as `allow_execution`. Every job
   capability creates private state. So withdrawing write authority stops queued and retried
   jobs, and the 5-second reauthorization stops running ones.
4. **Effect permits stand alone.** An effect permit carries the `authorize_effect` check only, and
   names capabilities, never resources or operations. Write authority is granted in its own
   document (`policies/private_writes_v1.toml`). It can be given or withheld independently of
   execution, reads and releases.
5. **Agents still cannot write.** The `baseline_agents_no_data_v1` forbid already covers
   `authorize_effect` for delegated agents. It now takes effect, because the check now runs.

## Consequences

- Same behaviour for current users: the three human roles that could run write tools hold the new
  write permit too.
- A new write tool cannot be added unchecked:
  `tests/services/test_stabilization_writes.py::test_every_write_capability_is_covered_by_the_write_permit`
  fails if an executable write tool has no write permit, or if the permit names a read-only tool.
- Tests that fail on the old code: removing only `private_writes_v1` hides and refuses writes
  while reads and releases keep working, and refuses a grant for a queued job.
- The console playground already simulated `authorize_effect`; its answers now match the gateway.
