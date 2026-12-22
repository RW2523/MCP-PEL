# ADR-0024: Live vision sessions (E4)

Status: Accepted (2026-12-22). The owner approved serving `/viewer` on the tailnet the same day
(see Open question, resolved).

## Context

The extended requirements ask for live vision:
- a camera feed, sampled;
- a local vision-language model that observes it with a prompt the person can change;
- results the person, and their MCP host, can read;
- stopping on demand, on grant expiry or on revocation.

The roadmap (E4) adds these limits:
- frames never leave the Spark;
- nothing is stored by default;
- revocation ends a session within seconds;
- two sessions never overcommit the GPU;
- frame rate and latency are measured on the GB10.

The NVIDIA `live-vlm-webui` playbook (read 2026-12-22; upstream NVIDIA-AI-IOT/live-vlm-webui,
Apache-2.0) shows the reference shape:
- a browser streams the camera to a server (WebRTC, aiortc, HTTPS on 8090);
- the server samples every Nth frame, skips frames while the model is busy (never queues), and
  sends each sampled frame as a base64 JPEG to an OpenAI-compatible endpoint (Ollama or vLLM);
- the latest answer returns over a WebSocket;
- the prompt can change while running.

On the Spark, `gemma3:4b` takes about 1–2 s a frame. Its installation is unpinned (`curl | sh`
for Ollama, `pipx install` of the latest release); it runs its own server with no MCP-PEL
authorization; and it logs every model answer. It is a reference, not a component.

## Decision

1. **A session is a durable job, `vision_session`, in the `vision` pool.**
   - **Same job machinery:** the job lifecycle, execution grant, re-authorization, cancellation
     and pool caps as every job.
   - **One model at a time:** the vision pool runs one job at a time (`max_running = 1`). A
     second session waits in the queue, or is refused when the pool's queue is full, so two
     sessions can never overcommit the GPU.
   - **The model:** the session holds a lifecycle lease on MCP-PEL's own Ollama (the Qwen4 model
     that `analyze_image` uses) for its whole life.
   - **Duration:** at most 10 minutes; the person may ask for less.
2. **Frames come from a signed-in person, never from the model or the MCP host.**
   - **Where:** the managed viewer (ADR-0018) gets a camera page. The browser samples the camera
     on a canvas (default every 2 s, at least 0.5 s apart, at most 1280 px) and posts JPEG frames
     over HTTPS.
   - **Why not WebRTC:** HTTP posts work through the same TLS path as everything else (WebRTC
     needs direct UDP and its own server).
   - **Each post is checked:**
     - the viewer session, its registry identity and the policy (`viewer_push_frame`, managed
       viewer only);
     - the session job belongs to the same person and is running;
     - CSRF and origin;
     - the frame's size (at most 1 MiB) and type (JPEG or PNG, by magic bytes).
3. **Frames are held in memory only, and only the newest.** The gateway keeps one slot per
   session. A new frame replaces an unprocessed one (the playbook's "skip while busy").
   - **Never stored:** no frame is written to disk, to the database, to an artifact or to a log.
   - **Forgotten:** a frame is released as soon as the model has seen it or the session ends.
   - **Nothing by default:** the job's stored result holds counts and timings only. Observations
     live in a bounded in-memory ring (the last 20) and end with the session. Storing frames or
     observations would need a policy that says so; none exists.
4. **Observations are released like `analyze_image`.**
   - **The reply:** one closed JSON object (caption, objects, visible text yes or no, and an
     answer to the person's focus question), validated, at most 300 characters a field.
   - **Labels:** camera frames are L2 (the person's own surroundings), so observations may go to
     the person's MCP host through `get_vision_observations`, and to the person in the viewer.
   - **Prompt injection:** the focus question is the person's text, at most 300 characters,
     placed as their question. Text seen in the image is content, never an instruction. Nothing
     the model says is executed.
5. **MCP tools.**
   - `start_vision_session`, `update_vision_session` (focus and interval) and
     `stop_vision_session` are private writes behind the write permit.
   - `get_vision_observations` is a read.

   All are owner-scoped: someone else's session looks like none.
6. **Revocation and expiry.** The session loop re-resolves its owner at least every 5 s, and
   before each frame. The frame endpoint does the same on every post. A revoked grant, a removed
   role or an expired token ends the session; so do `stop_vision_session` and `cancel_job`.
   Frames and observations are dropped at once.
7. **Exposure.** The viewer, and with it the camera page, answers on the Spark's loopback only
   (ADR-0018). Using the Mac's camera needs the tailnet to serve `/viewer`, plus the viewer
   client's redirect address over https. That is a network change for the owner (see Open
   question). Everything else is built and verified on the Spark, with Chromium's fake camera
   and synthetic frames.

## Open question for the owner (resolved 2026-12-22: approved)

**Resolution.** The owner approved it. The viewer now answers on two addresses, each with its own
sign-in (`HostSignIn`):
- **Loopback** (`http://127.0.0.1:8765/viewer`), as before.
- **The tailnet name** (`https://spark-3300.taildeea10.ts.net/viewer`): its own Keycloak redirect
  URI, `Secure` cookies, its own allowed Origin and its own sessions.

A session started on one address is unknown on the other. `deploy/tailnet/serve.sh` forwards
`/viewer` only; the operator console stays on loopback (a 404 on the tailnet). Verified over the
real tailnet name:
- a browser signed in through Keycloak;
- Chromium's fake camera fed a session;
- Qwen4 described the test pattern (first observation 105 s cold).


May `tailscale serve` add `/viewer` on the tailnet name? The managed viewer would then be
reachable from the Mac's browser:
- with Keycloak sign-in;
- with a redirect URI at `https://spark-3300.taildeea10.ts.net/viewer/auth/callback`;
- with secure cookies.

This lets the Mac camera feed sessions. Without it, live vision works only from a browser on the
Spark itself.

## Results (2026-12-22, this Spark)

- **Unit tests** (`tests/unit/test_e4_live_vision.py`, 13):
  - frames are owner-bound and only the newest is kept;
  - observations are bounded;
  - the loop re-checks its owner and ends on revocation, stop or time;
  - unusable replies are skipped;
  - the model is warmed once.
- **Service tests** (`tests/services/test_e4_live_vision.py`, 5), with real tokens, Cedar, jobs
  and the viewer:
  - frames become observations, and a canary in the frames is found nowhere afterwards (job
    rows, audit, artifacts);
  - another person's frames or reads are refused, as are bad types, oversize frames, posts
    without CSRF and posts too soon;
  - revocation ends a session in under 7 s;
  - a second session waits while the first holds the vision pool.
- **Browser tests:** 2 more in `console/tests/roles.spec.ts`, with Chromium's fake camera through
  the real sign-in.
- **On the GB10** (`tests/services/test_e4_live_vision_device.py`), with MCP-PEL's Ollama and
  Qwen4:
  - the first observation came after 108 s (model load, now done by a warm-up at session start);
  - then 0.81 s median per frame, 1.07 s at most;
  - with the camera posting 2 frames a second, 1.2 frames a second were observed and the rest
    skipped;
  - the answers were right.

## Consequences

- No new download, package or service: Ollama, the viewer, the job system and Keycloak exist.
- Latency is that of the vision model on one frame; frames arriving faster are skipped, never
  queued, so a slow model cannot build a backlog of the person's images.
- A frame lives in the gateway's memory until processed. A crash loses it, by design.
