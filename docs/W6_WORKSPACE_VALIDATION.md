# W6 workspace validation (2026-12-27)

What `docs/PRODUCT_COMPLETION_REQUIREMENTS.md` section 11 asks, how it was checked on this Spark,
and what is left. Everything here ran **without the GPU** (cooling hold): the models behind chat
and documents are the scripted stand-ins the W2 tests use. Synthetic identities and data only.

## Result

| Check (section 11) | How | Result |
|---|---|---|
| Mac browsers | — | **not run**: needs the owner's Mac (R1). Chromium on the Spark is the only browser here; WebKit and Firefox would need a browser download |
| iPhone and Android browsers | — | **not run**: needs the owner's phones (R1). Phone sizes are emulated in Chromium (below) |
| Desktop and tablet viewport sizes | every section at 1440×900, 1024×768, 768×1024 and 360×640 (plus 390×844 from W5): no horizontal overflow, the right navigation for the size | browser test |
| Multiple authorized users | two people and one person on two browsers work in parallel; each sees only their own conversations and files; someone else's conversation is 404 for GET, PATCH and DELETE | services test |
| Multiple enrolled devices | a device is an enrolled client (W1, owner decision: enrolment stays in scripts); browsers of one person are sessions. Two browsers of one person share their work; revoking the device ends every session at once (W1); a deactivated person is signed out of every browser and MCP at once | services tests |
| Expired sessions | idle 15 min → 401; 8 h absolute even while in use → 401; a Keycloak sign-in that cannot refresh → 401 and the session is gone; a new sign-in finds the person's work. The page closes at the next request that finds the session ended, with nothing left on screen | services and browser tests |
| Revoked permissions | a removed role takes its tools and sections away at once, on the relay and MCP alike, and they come back at once; a revoked grant withdraws answers (W2); a revoked device ends sessions (W1) | services tests |
| Interrupted connections | the page shows Offline and keeps what was loaded, and recovers when the network returns; a message whose reply was lost is sent again with the same key, so the server returns the first answer instead of starting a second job | browser tests |
| Concurrent jobs | the per-person job limit (8) counts MCP and the workspace together; six parallel submits from both channels at the limit are all refused with the same code; a canceled job frees its place | services test |
| Resource exhaustion | request bodies are bounded before they are read (declared length over the limit → 413 at once; a streamed body is cut off at the limit); the per-session request budget (W1); conversation, project, note and message caps (W2); artifact quota (E1); pool backpressure (E2) | services and unit tests |
| Invalid or malicious requests | deep JSON, non-objects, form bodies, broken UTF-8, NUL characters in text, ids and searches, SQL-looking ids and searches, long ids, path traversal, unknown tools, someone else's CSRF token, a forged cookie, a foreign Host, non-ASCII handles, CSRF tokens and sign-in states: each refused with a 4xx, never a server error | services test |
| Same policies as MCP | for three people and every tool the workspace relays, empty and invalid arguments end in the same outcome code over the relay and over MCP; the tools shown equal `tools/list`; NUL text is refused alike; one job limit across both | services tests |

## Defects W6 found and fixed (each with a regression test that fails on the old code)

| Defect | Fix | Test |
|---|---|---|
| The workspace and the console read a whole request body into memory before checking its size (the MCP endpoint had the SDK's limit) | `pel_core.web.body.read_limited`: a declared length over the limit is refused before reading; a stream is cut off at the limit | `tests/unit/test_w6_bodies.py`, `test_oversized_bodies_are_refused_before_they_are_read` |
| Deeply nested JSON to the tool relay raised `RecursionError` (a server error) | `load_json` treats it as invalid (422) | `test_invalid_and_malicious_requests_...`, unit |
| A NUL character in text reached PostgreSQL, which cannot store it: a server error (`DataError`) for workspace titles, names, notes and messages, and `INTERNAL_ERROR` over MCP for tools that queue a job | refused at the gateway before any handler (`INVALID_SCHEMA`, every channel), in the workspace's text fields, and in workspace ids and searches (422) | `test_invalid_text_is_refused_alike_over_mcp_and_the_workspace`, `test_invalid_and_malicious_requests_...`, unit |
| `hmac.compare_digest` raises `TypeError` on non-ASCII text: a crafted session handle, CSRF header or sign-in state caused a server error | `pel_core.web.session.same` compares UTF-8 bytes | `test_invalid_and_malicious_requests_...`, unit |
| The mounted workspace and viewer answered an unhandled error with a bare 500 (their own error page answered before the gateway's FailClosed) | `Middleware(FailClosed)` inside each app; a static check covers every `Starlette(...)` in the source | `tests/unit/test_w6_bodies.py` |
| The page noticed an ended session only at its next status check (up to 20 s), keeping the person's content on screen | any 401 closes the page at once and says why | `console/tests/workspace.spec.ts` |
| Each click on Send made a new request key, so resending after a lost reply started a second job | the key is kept for the same text until it is delivered | `console/tests/workspace.spec.ts` |
| At tablet portrait width (768 px) the Automation section was 34 px wider than the screen: the content column could not shrink below its widest child, and the access-request form kept four fields in one row from 640 px | `min-w-0` on the content column; the form is two columns on a tablet and one row from 1024 px | `console/tests/workspace.spec.ts` (every section at four sizes) |

## Not covered here

- Real Mac, iPhone and Android browsers (R1, the owner's devices). WebKit or Firefox engines on
  the Spark would need a browser download, which needs the owner's approval.
- The real models: chat, documents and live vision used scripted stand-ins (cooling hold).
- The microphone (A1).
