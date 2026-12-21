# ADR-0012: Connecting the planner to live execution (`ask`)

Status: Accepted (P4.5, 2026-12-21).

## Context

The Qwen4-35B-A3B-FP8 planner (owner decision 2026-12-20) had been benchmarked but was not
connected to the gateway. CLAUDE.md: the model is never the authorization, privacy, security or
disclosure authority; its output is untrusted input to the planner validator.

## Decision

1. **One capability, `ask`**, takes a request in plain words (up to 2,000 characters) and runs as
   a durable job (P3) with an execution grant re-checked at each attempt and every 5 s while it
   runs. Policy `private_assistant_v1` permits `ask` itself; it permits nothing else.
2. **The planner sees only what the person can see**: the capabilities `visible_capabilities`
   returns for the owner's re-resolved context, restricted to those the validator has input models
   for (`compute_privately`, `list_capabilities`). `ask` cannot plan `ask` or job tools.
3. **Validation decides what may run** (`validate_proposal`): closed schemas, visible
   capabilities only, the intent must agree with its steps, no duplicate steps, at most 6 steps.
   One bad step rejects the plan.
4. **Every step goes through `GatewayService.call`** with the owner's context: execution policy,
   read and release policy, the release guard, the disclosure ledger, a signed receipt and an audit
   record, exactly like a direct call. The plan grants nothing.
5. **Replanning is bounded**: one replan after a denied or failed step, told only typed outcome
   codes (never result text); a step identical to a denied one is dropped even if proposed again.
6. **The answer is checked deterministically**: the model explains only released values; every
   number in its answer (any size) must equal a released value or the sum or difference of two,
   with no number words or scale suffixes. Otherwise the answer is withheld and only the released
   values (with receipts) are returned. Refusals and capability lists get fixed, model-free text.
7. **The planner is an application**: the vLLM container is started, leased, evicted and stopped
   by the lifecycle manager (P4.4); the job passes its grant to the adapter for each model call.

## Consequences

- Verified on the GB10 with the real planner: an aggregate answered and grounded (value equal to a
  direct call, with a receipt); a too-small group refused by the release guard and not retried;
  an injection attempt classified `not_permitted` with nothing run.
- PEL-Bench v1+v2 through the hardened profile and the stricter validator: unchanged quality
  (overall 0.931, plan security 1.000, interpretation grounded 1.000).
- `generate_text` and future capabilities need input models (and intents) before the planner may
  use them; adding one is a reviewed change to `INPUT_MODELS` and `INTENT_CAPABILITIES`.
- A model call is not cancellable mid-request; cancellation is seen between calls (each bounded).
