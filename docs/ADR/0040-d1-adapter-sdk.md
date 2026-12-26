# ADR-0040: D1 application adapter SDK and certification

Status: Accepted (2026-12-26) for the SDK, the manifest's data and secret declarations, the
scaffold and the certification kit. The OpenAPI importer and the MCP server bridge build on it
and get their own ADRs. Requirements: `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 16.

## Context

Every application MCP-PEL runs (Ollama, vLLM twice, TensorRT-LLM, ComfyUI, the mock) already
follows one contract: a reviewed TOML manifest (blueprint 12.3, `AdapterManifest`), the
`ApplicationAdapter` protocol (compatibility, start, health, stop, `execute` with a verified
grant and a cancel callable), a confined step per call (`IsolatedAdapter`, ADR-0029) and the
shared contract suite. What D1 asks for that was missing:

- the manifest did not say which data an application may receive, how its results may be
  released, or which settings and secrets it needs;
- there was no packaged surface, template, scaffold or developer documentation;
- registering an application's job tools meant editing eight places by hand, and only scattered
  tests noticed a missing one.

## Decision

1. **One public surface, `pel_core.sdk`**: the contracts, the protocol, the errors, a small
   `AdapterKit` of helpers (grant required, parameters parsed into a strict model, cancellation
   checks, a loopback-only HTTP client that never follows redirects) and the certification kit.
   Nothing new is loaded dynamically: an adapter is still a reviewed module in this repository.
2. **The manifest declares data handling** in a required `[data]` table:
   - `max_input_label`: the highest data label the application may receive, at most `L2`
     (no model or media application ever receives L3 or L4 content; the jobs already enforce
     L2 and below, and certification refuses a manifest that claims more);
   - `release`: the release formats its tools may use; it must cover every bound tool's
     `release_formats`;
   - `outputs = "inherit"`: results carry the highest label of their inputs (the only value).
3. **Settings and secrets are referenced by name only**: optional `[[settings]]` (an
   environment variable name and its purpose) and `[[secrets]]` (a file name read through
   `pel_core.secrets` from an owner-only directory). Never a value, path or URL; certification
   refuses anything else.
4. **Certification** (`pel_core.sdk.certify`, `tools/certify_adapter.py`) has two parts:
   - static, for every manifest: safety fields, label ceiling, release coverage, secret and
     setting names, every bound tool real, and for each bound job tool every registration
     place (pool file, memory budget, policy name, forecast app, step permission, step limits,
     write permit, catalog group);
   - dynamic, for an adapter that can run here: idempotent start and stop, health following
     them, refusal without a grant, of an unknown operation and while stopped, and a
     cancellation that is honoured.
   A device adapter runs the dynamic part only on the Spark (`tests/spark`), as before.
5. **Scaffold** (`tools/new_adapter.py <id>`) writes a draft (manifest with
   `support = "proposed"`, an adapter skeleton and a test) under `adapters/drafts/<id>/`. The
   gateway never reads `adapters/drafts/`; activation is a reviewed change that moves the
   manifest to `adapters/manifests/` and passes certification.

## Consequences

- All six manifests gained `[data]`; the mock is L0, the five applications L2.
- A missing registration place is now one certification failure naming the place, instead of a
  refusal at start or an unrelated test failing.
- The label ceiling is declared and certified, and still enforced by the jobs themselves; the
  confined step does not yet see labels (future work, recorded in `docs/LIMITATIONS.md`).
- The OpenAPI importer and the MCP bridge will generate drafts through this scaffold and must
  pass the same certification before activation; neither can widen a permission on its own.
