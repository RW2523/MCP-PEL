# ADR-0042: D1 OpenAPI importer: drafts for local applications only

Status: Accepted (owner decision, 2026-12-26). Requirements:
`docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 16 ("Generate draft adapters from approved
OpenAPI specifications. Require review before activation. Never automatically expand
permissions or enable all imported endpoints.")

## Decision

1. **Input**: one OpenAPI 3.0/3.1 document from a file the operator gives, JSON or YAML
   (`yaml.safe_load`, only when PyYAML is installed; it is a development dependency here, via
   detect-secrets). Never fetched: a `$ref` outside the document refuses the whole document.
   At most 2 MiB, 200 operations, nesting depth 8.
2. **Local applications only**: the base URL is the operator's `--base-url` and must be
   `http://127.0.0.1:<port>` (SDK `loopback_url`); the document's `servers` are ignored.
3. **Output**: a draft under `adapters/drafts/<id>/` (the ADR-0040 scaffold, which the gateway
   never reads) plus `operations.toml`: per operation its method, path, summary, side effect
   (GET none, others private write, DELETE destructive), and closed, bounded input and output
   schemas (path and query parameters plus a JSON body; strings at most 20 000 characters,
   arrays at most 1000 items). **Every operation is `enabled = false`.**
4. **Not importable** (kept with a reason, never enableable as is): free-form objects,
   `oneOf`/`anyOf`/`allOf`/`not`, binary or non-JSON bodies, header or cookie parameters,
   responses that are not a JSON object.
5. Activation is the ADR-0040 path: review, register each tool, its policy and write permit,
   and pass `make certify`. The importer adds no tool, policy, permit or egress destination.

## Consequences

- External APIs are out of scope until the owner decides otherwise (they would also need an
  egress destination under ADR-0027).
- A spec with server URLs elsewhere is still importable for a local app: only the operator's
  loopback base URL is ever written.

## Correction (2026-12-31)

Each operation lists its parameters in `[[operations.parameters]]` with the application's own name beside ours. Two
parameters whose names become the same in ours are refused by name; before, one of them was lost.
