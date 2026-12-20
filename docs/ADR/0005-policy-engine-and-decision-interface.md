# ADR-0005: Policy engine and decision interface

Status: Interface accepted (P0). Engine accepted by the owner on 2026-12-20 (decision D3:
Cedar via `cedarpy`). Being implemented in P2.

## Context

Authorization must be default-deny, deny-overrides-allow, and checked separately for execution,
reads, effects, release and artifact access. The blueprint says to reuse OPA/Rego or Cedar rather
than build an engine.

## Accepted now: the interface

- Five separate checks (`PolicyCheck`): `allow_execution`, `authorize_read`, `authorize_effect`,
  `allow_release`, `allow_artifact_access`. Permission to run never implies permission to release.
- Every check returns an immutable `PolicyDecision`. The model itself enforces that:
  - anything other than `allow` grants no resources, backends or output;
  - an `allow` names its policy and expires;
  - a release `allow` carries an `OutputContract`, and an output contract that permits aggregates
    must set a minimum group size;
  - a review ID exists exactly when approval is required.
- `PolicyDecision.deny(...)` is the default outcome. Reason codes are for audit and are not shown
  to callers.

## Proposed for P2: the engine

Cedar, embedded through `cedarpy` (version 4.12.2 publishes aarch64 wheels for Python 3.13;
checked on PyPI, not yet installed or tested here). Reasons: its semantics are default-deny with
forbid-overrides-permit, which is exactly the required rule; it runs in-process, so there is no
policy service to secure or to be unavailable; policies are analysable.

Alternative: OPA with Rego as a sidecar container — more widely used and more expressive, at the
cost of another network hop and service on the security path.

For P1 the engine is a small explicit allow-table behind the same interface, test mode only.

## As built in P1 (test mode only)

`StaticPolicyEngine` evaluates a tuple of `PermitRule` objects (`pel_core/policy/demo.py`) behind
the `PolicyEngine` protocol. A rule lists roles, capabilities, recipient profiles, an optional
purpose, resources, operations and an output contract; there are no deny rules and no wildcards.
Every check first rejects an identity outside its time window. An allow decision expires after 30
seconds or when the grant expires, whichever is sooner. `authorize_effect` and
`allow_artifact_access` always deny. The rules live in code, not in a `policies/` directory,
because loading policy from files is part of decision D3.

## As built in P2

`CedarPolicyEngine` replaces the P1 table in both modes. Documents in `policies/*.toml` are
validated (unknown fields, missing conditions, permits for effects or artifacts, and full-record
releases all refuse the whole set), compiled to Cedar and validated against a Cedar schema at
start-up. Evaluation errors, unknown policy ids and two permits with different release contracts
deny. A delegated agent is permitted something only if both it and its sponsor are. The policy set
hash is recorded in `pel.policy_versions` and in every receipt.

## Consequences

The engine can be swapped without touching callers, because callers only see `PolicyDecision`.
Policy files are versioned, schema-validated and reviewed; planners and models cannot edit them.
