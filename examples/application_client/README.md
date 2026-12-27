# Sample application

A working client of the [application API](../../docs/APPLICATION_API.md), in plain Python (3.11 or newer, no
packages). Synthetic data only.

- `pel_client.py`: the client to copy or read: browser sign-in with PKCE, token renewal, errors,
  jobs, conversations, files, events.
- `demo.py`: a guided tour of every part of the API, ending with revoked access.

## Run it on the Spark

The API is served on the Spark's own address only, so run this there. Start the services
(`make stack-up`) and the gateway with `PEL_ENABLE_APP_API=true`.

1. The owner registers the application (once):

   ```bash
   uv run pelctl add-app pel-app-sample --tenant tenant-synth-a --scope conversations:read --scope conversations:write --scope local_inference:write --scope jobs:read --scope jobs:write --scope private_files:read --scope private_files:write --scope document_search:read --scope document_search:write --scope self_service:read
   ```

   ```bash
   uv run python tools/keycloak_setup.py app pel-app-sample --redirect http://127.0.0.1:8912/callback
   ```

2. Run the tour. `<issuer>` is `PEL_ISSUER_URL` from `~/.config/mcp-pel/pel.env`:

   ```bash
   uv run python examples/application_client/demo.py --issuer <issuer> --no-models --revocation
   ```

   `--no-models` skips every step that would run a model on the GPU. Without it, the tour also holds
   a conversation and indexes a document. `--print-url` prints the sign-in address instead of
   opening a browser. If the issuer is the Spark's Tailscale name, the browser must be able to find
   that name; for Chromium on the Spark, `--host-resolver-rules` takes the output of
   `uv run python tools/host_rules.py`.

3. When it asks, revoke the application from another terminal. The next request is refused:

   ```bash
   uv run pelctl revoke-app pel-app-sample
   ```

   Revoking is final: to run the tour again, register another name (`--client-id`).

## What it shows

| Step | Look for |
|---|---|
| Sign-in | the system browser, PKCE, `state` and `nonce`; the application never sees the password |
| Discovery | only the tools and models that both the person and the application may use |
| Conversation | start, ask, continue; the person's workspace shows the same conversation |
| Files and documents | details only; indexing and deleting a document |
| Jobs | an idempotency key (sent twice, one job), status, result, cancellation |
| Events and notifications | content-free, followed with a cursor |
| Denied | outside the scopes, someone else's job and an unknown tool all look the same |
| Revoked | the next request fails, the tokens are forgotten |

## How the tokens are kept

In memory only. They are never printed, logged, written or put in an address; `repr` hides them. They go
to the API and the sign-in service only: no redirect is followed and no proxy is used. Plain http is
accepted to this machine only.

## How it is tested

`console/tests/sample-client.spec.ts` runs the whole tour with a real Keycloak sign-in in Chromium, a
stand-in model and a real revocation. `tests/unit/test_ap4_client.py` covers renewal, foreign answers,
redirects and proxies. It has not been run against the real models or from another machine.
