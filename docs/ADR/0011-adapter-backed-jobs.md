# ADR-0011: Adapter-backed jobs and the first inference capability

Status: Accepted (P4.2, 2026-12-20).

## Context

P4.1 gave MCP-PEL its own Ollama container. P4.2 exposes it as `generate_text`. Calls into an
application adapter need the verified execution grant (the adapter refuses without one) and a
lifecycle lease, and a cold model load takes about 95 s, longer than an MCP host will wait on a
single call.

## Decision

1. **Async with a short wait.** `generate_text` queues a durable job and waits up to 20 s
   (default 15) for it. If the job is still running, the caller polls `get_job_status` and reads
   the text with `get_job_result`, both owner-scoped. One job model for every long operation.
2. **The server chooses the model.** The input schema has no model field; the handler always
   uses `qwen4:35b-a3b`, ignores anything else stored in the job row, sends `think: false`, and
   returns only `text`, a fixed model label and a token count, under a closed output schema
   (text at most 32,000 characters).
3. **Adapter-backed handlers run in the gateway process, not the P3.7 sandbox.** They only make
   typed calls to a loopback adapter that is itself isolated in a container (no internet route,
   read-only models, capped). Running the HTTP client in the sandbox would need a network
   exception that weakens it for every job. Untrusted code stays in the sandbox; adapter calls
   never execute caller-supplied code.
4. **Each attempt holds a lifecycle lease and the verified grant.** The application's memory is
   reserved when it starts (manifest peak, 60 GiB for Ollama) and released when it stops: after
   15 idle minutes, or when the gateway shuts down.
5. **Failures become fixed codes.** "Application backing off" or "not enough memory" put the job
   back in the queue without spending an attempt; other outcomes end it as `failed` with a code
   such as `app_failed` or `adapter_model_not_allowed`. Backend messages are never stored.
6. **Cancellation is cooperative and streamed.** The adapter streams tokens and checks for
   cancellation between them, then closes the stream, which stops Ollama generating. During model
   load and prompt processing no tokens arrive, so a cancellation then takes effect at the first
   token.
7. **Off by default.** `PEL_ENABLE_LOCAL_INFERENCE=true` registers the capability. When it is
   off, the tool is neither listed nor callable.

## Amendment (audit, 2026-12-21)

- **Revocation reaches running work.** While any job runs, the worker re-checks its owner and
  policy every 5 s (`reauthorize_every`). A failed or erroring check stops the job, which ends
  `not_authorized` with its result discarded. Cancellation of a generation takes effect at the
  next token.
- **One controller.** The gateway that manages applications holds a PostgreSQL session advisory
  lock for its lifetime; a second one refuses to start. A crashed process's session ends, which
  releases the lock.
- **Housekeeping runs in its own thread**, so a long job never delays reservation renewal; a
  lapsed reservation is taken again.
- Job-creating tools are `private_write`, not read-only.

## Consequences

- The caller's prompt and the generated text are stored in the job row in PostgreSQL on the
  Spark. They never appear in logs or audit records (tested). Job rows have no retention limit
  yet: a purge is a P4 follow-up (see KNOWN_ISSUES).
- The generated text goes back to the MCP host, which may pass it to its own LLM. The prompt
  came from that host, and the capability reads no stored data, so no private data is released.
  Capabilities that read private data (RAG, P5) will need the release guard and ledger as well.
- Lifecycle state is still in memory (P4.3 moves it to PostgreSQL).
