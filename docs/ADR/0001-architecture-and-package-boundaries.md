# ADR-0001: Architecture and package boundaries

Status: Accepted (P0)

## Context

The blueprint names fifteen logical modules (gateway, identity, policy, registry, planner,
scheduler, lifecycle, runtime, flow, context, guard, audit, artifacts, jobs, bench) and says they
do not need to be separate services. Its example tree puts them under a top-level `core/` folder.

## Decision

- One installable Python package, `pel_core`, in a `src/` layout. Logical modules are subpackages
  (`pel_core.gateway`, `pel_core.policy`, …) added in the phase that needs them.
- `src/pel_core/` instead of the blueprint's top-level `core/`: `core` is an ambiguous import name,
  and the `src/` layout means tests run against the installed package, not loose files.
- Adapters that run real applications execute in isolated worker processes or containers and talk
  to the core through typed contracts. They are never imported into the gateway process.
- Import direction is one-way: `schemas` imports nothing else from `pel_core`; `policy` and `guard`
  never import `gateway`; nothing imports `synthetic` outside test mode.

## Consequences

- No network hop between policy check and execution in the control plane, so there is no gap to
  defend there. The cost is that a control-plane bug is not contained by a process boundary;
  worker isolation (ADR-0010, P3) is where containment comes from.
- Splitting a module into a service later means replacing an import with a client behind the same
  contract. The contracts are the stable part.
