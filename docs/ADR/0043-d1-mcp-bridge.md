# ADR-0043: D1 MCP server bridge

Status: Accepted (owner decision, 2026-12-26: build it and test it with a synthetic server
written here; each real server is added later as a reviewed file, after the owner approves its
download). Requirements: `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 16 ("MCP server
bridge").

## Context

Third-party MCP servers are useful, and dangerous: their tool descriptions are written by
someone else and go straight to a host's model (prompt injection, "tool poisoning"), their
definitions can change after review ("rug pull"), their results are untrusted text, and they
run with whatever network and files their process has.

## Decision

1. **A reviewed file per downstream server**, `bridge/servers/<id>.toml` (empty by default;
   `PEL_ENABLE_BRIDGE` off by default): its source and licence, its runtime, its limits, and an
   explicit allowlist of tools. Each listed tool has MCP-PEL's own name (`bridge_` prefix, so it
   never shadows a built-in), MCP-PEL's own reviewed description, closed input and output
   schemas, an output label (at most L2) and the **digest** of the downstream definition that
   was reviewed (name, description, both schemas).
2. **Discovery and calls go through the gateway's one path**: a bridged tool is a capability
   like any other, so Cedar decides who sees and calls it (default deny: a tool without a
   permit is invisible), every call is audited, and the declared output schema is checked
   before the result leaves. The downstream server's own descriptions are never shown.
3. **Every call is one confined step** (`pel_core.sandbox.bridge_step`): Landlock, seccomp and
   rlimits with **no network at all** and the Python interpreter as the only program it may
   run; the step starts the server as its child over stdio (the child inherits every layer),
   lists its tools, refuses if the called tool's definition no longer matches the reviewed
   digest (recorded as a `bridge_tool_changed` incident), calls it, and returns only its
   structured result, bounded. Unstructured results, errors and timeouts are refused with codes
   only; the server's text is never passed on.
4. **Runtime**: only `python_module`, modules under `pel_core.bridge.servers` (MCP-PEL's own
   code) for now. A downloaded server needs a new reviewed runtime (a pinned program and its
   digest, run the same confined way) and the owner's approval of the download first.
5. Bridged calls are **short and synchronous** (the file's timeout, at most 120 s): no queue,
   no retry, no side effects (only `side_effect = none` tools in this slice).

## Consequences

- A synthetic server (`pel_core.bridge.servers.synthetic`) proves the path, including the
  misbehaviours: a result that breaks its schema, an attempt to reach the network, and a
  description that tries to instruct the caller's model.
- A bridged tool's result is still the downstream server's text inside a closed schema: the
  schema and label bound it, but text fields can carry instructions aimed at a host's model.
  Reviewers should prefer numeric and enumerated outputs; this is recorded in
  `docs/LIMITATIONS.md`.
- No token, credential or person is ever passed to a downstream server; it sees only the
  arguments of the call.
