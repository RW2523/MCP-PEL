# Application adapter SDK

How to add an application to MCP-PEL (D1, ADR-0040). Read
`docs/references/APPLICATION_INTEGRATION_GUIDE.md` first: the playbook-first checklist comes
before any code. Everything here is local work: nothing is downloaded, installed or started by
the SDK.

## What an adapter is

A reviewed Python module in `src/pel_core/adapters/` plus a reviewed manifest in
`adapters/manifests/<id>.toml`. The gateway never loads code or manifests from anywhere else.
Each call runs in its own confined step (`IsolatedAdapter`, ADR-0029): Landlock, seccomp, a
per-job cgroup, and a network connection to its one loopback port only.

The adapter implements `pel_core.sdk.ApplicationAdapter`:

| Method | Must |
|---|---|
| `manifest()` | return the reviewed manifest |
| `check_compatibility()` | check the pinned image, model files and platform; never install |
| `start()` / `stop()` | run the reviewed profile script with fixed arguments; idempotent; touch only its own instance |
| `health()` | say whether its own instance answers, with model identity where it has one |
| `execute(operation, parameters, grant, should_cancel=...)` | refuse without a grant, refuse unknown operations and when stopped, parse parameters into a closed model, check `should_cancel` between units of work, return a bounded `RunResult` |

Errors are `AdapterRefused("<code>")` (a lowercase code, never upstream text) and
`AdapterCanceled`.

## The manifest

Fields from blueprint 12.3, plus (ADR-0040):

```toml
[data]
max_input_label = "L2"   # at most L2: no application ever receives L3 or L4 content
release = ["summary"]    # every release format its tools use
outputs = "inherit"      # results carry the highest label of their inputs

[[settings]]             # optional, by name only
name = "PEL_EXAMPLE_PORT"
purpose = "The loopback port of MCP-PEL's own instance."

[[secrets]]              # optional, a file name in the owner-only secrets directory
name = "example_api_key"
purpose = "Read through pel_core.secrets; never logged."
```

The schema is `docs/schemas/adapter-manifest.schema.json` (a test fails if it drifts).

## Helpers (`pel_core.sdk`)

| Helper | Does |
|---|---|
| `require_grant(grant)` | refuses `no_grant` |
| `parse(Model, parameters)` | a closed Pydantic model, or `invalid_parameters` without echoing a value |
| `check_cancel(should_cancel)` | raises `AdapterCanceled` |
| `loopback_client(url, timeout)` | `http://127.0.0.1:<port>` only, redirects never followed |
| `bounded_json(response)` | a JSON object of at most 8 MiB, else `backend_error` |

## Steps

1. Read the playbook and record the application in the integration guide (section 3 template).
2. `uv run python tools/new_adapter.py <id> --tool <registered_tool>` writes a draft to
   `adapters/drafts/<id>/`: manifest (`support = "proposed"`), adapter skeleton and a test.
3. Fill in the source, licence, pinned image digest, profile script and operations.
4. `make certify MANIFEST=adapters/drafts/<id>/<id>.toml` names every gap. Typical ones for a
   new application: `step_limits` and `step_permission` (add it to
   `sandbox.isolated_adapter.STEP_LIMITS` and `sandbox.adapter_executor.APPS`); for a new job
   tool also `pool_file`, `memory_budget`, `forecast_app` and `write_permit` (the eight places
   in `docs/DEVELOPMENT_LEARNINGS.md`).
5. Move the manifest to `adapters/manifests/`, the adapter to `src/pel_core/adapters/` and the
   test to `tests/unit/`; add the adapter to the contract suite
   (`tests/contract/test_adapter_contract.py`) and, for a device adapter, a test in
   `tests/spark/`.
6. `make check` and `make docs` (which certifies every manifest). Label it `mock-tested` after
   the offline suites pass and `device-verified` only after the designated test on the Spark,
   with measured resources.

Downloads, images, packages and model starts still need the owner's approval first.

## From an OpenAPI document (ADR-0042)

For an application MCP-PEL runs itself on 127.0.0.1:

```bash
uv run python tools/import_openapi.py spec.json --app <id> --base-url http://127.0.0.1:<port>
```

It writes the same draft as step 2 plus `operations.toml`: every operation with its method,
path, side effect, closed schemas and a parameter table (our name beside the application's own name), all
`enabled = false`. Two parameters whose names become the same in ours are refused by name. Operations it cannot type closely
are listed with `importable = false` and a reason. Review each one you want, then continue at
step 3. Nothing is fetched; a `$ref` outside the document refuses it.

## Certification

| Part | Checks | Where |
|---|---|---|
| Static | manifest valid and safe; no placeholder licence, source or digest; tools registered; release formats declared; each job tool in the pool file, memory budgets, forecast, step permissions, step limits and write permits | `make certify`, `make docs`, `tests/unit/test_d1_sdk.py` |
| Dynamic | compatibility; idempotent start and stop with health following; refusal while stopped, without a grant and of an unknown operation; cancellation honoured within 10 s | `pel_core.sdk.certify_adapter`, the contract suite, `tests/spark` for device adapters |

Certification proves the contract was followed. It does not replace review: the profile script,
the image and the model files are still reviewed by a person.
