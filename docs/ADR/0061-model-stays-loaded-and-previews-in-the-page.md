# ADR-0061: The main model stays loaded, and a person's own pictures show in the page

- Status: accepted (2027-01-01)
- Requirements: owner requests of 2027-01-01 ("the main model should be loaded always so it is always fast and instant",
  "I want the preview in the same window not in another tab")
- Related: ADR-0018 (managed viewer), ADR-0035 (workspace), ADR-0036 (chat), ADR-0038 (video), ADR-0060 (tools in the chat)
- It adds no tool: the scope stays at 81

## Context

The first answer after a quiet time waited 67 to 105 seconds while Qwen4 loaded: Ollama dropped the model after 10 idle minutes and
the gateway stopped the container after 15. A finished picture was only a link to the managed viewer, in another tab with another
sign-in. An answer also waited for two pauses: up to 0.5 s until a worker looked, and up to 2 s until the page asked again.

## Decision

1. **One switch, `PEL_KEEP_TEXT_MODEL_LOADED`**, off by default and on in the owner's gateway service. The gateway loads Qwen4 when
   it starts and again when it is gone (`pel_core.adapters.keep`). Loading sends the model's name, then one fixed made-up
   text, because the first real request after loading took 39 s.
2. **One place decides when the model leaves memory.** The container now keeps what it loaded (`OLLAMA_KEEP_ALIVE=-1`); the
   lifecycle manager never stops a kept application for being idle.
3. **Keeping it loaded gives way to everything else.** It never stops another application to make room, and it does nothing during an
   emergency stop, while the heat guard holds GPU work, or after an operator's unload until a job uses the model again. A job that
   needs the memory (the Auto planner, 82 GiB) still stops it; it comes back when there is room.
4. **Previews are a second, narrower way to a person's own file.** `GET /workspace/api/v1/previews/{id}` shows a PNG, JPEG, MP4 or WAV
   file inside the workspace page. ADR-0018 said that raw file content reaches a person only in the managed viewer. That changes
   for these four kinds only, by the owner's request:
   - its own Cedar permission (`workspace_preview_v1`); the viewer's permission is unchanged and still only for the viewer;
   - only the signed-in person's own file, checked in the store at every read (tenant, person, expiry, digest), label L2 at most;
   - someone else's file, a deleted one, an L3 one and another kind all look the same: not found;
   - every view is audited; the same headers as the viewer (no storing, no sniffing, no framing, same origin only);
   - never for an MCP host, a model or an application. Documents, JSON and HR records stay in the viewer, and so do downloads.
5. **Answers show sooner.** Storing a job wakes the waiting workers. The page asks about a young answer every 0.4 s for 12 s, then
   every 2 s, and never asks again before the last question was answered.

## Not decided here

**Words that appear one by one (streaming).** ADR-0036 keeps its rule: no model output reaches the browser before its release. Changing
it is a change of the security model and the owner's decision. (Decided later the same day: ADR-0063.)

## Consequences

- The model's memory stays in use while nobody works (figures: `docs/BENCHMARKS.md`).
- After an Auto question the chat model needs a minute or two to come back, once the planner has left.
- A new kind of file in `PREVIEWED` is a reviewed change, and only for a format that is rebuilt or checked before it is stored.
