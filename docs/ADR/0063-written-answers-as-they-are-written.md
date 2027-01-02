# ADR-0063: A written answer shows while the model writes it

- Status: accepted (2027-01-01)
- Requirement: owner decision of 2027-01-01 ("turn on Streaming"). It changes one sentence of ADR-0036, point 2: "No model output
  reaches the browser before release: there is no streaming of tokens"
- Related: ADR-0029 (confined steps), ADR-0032 (live grants), ADR-0036 (chat), ADR-0060 (tools in the chat)
- It adds no tool: the scope stays at 81

## What it is about

A long answer took many seconds and then appeared at once. Two kinds of answers must be kept apart:

| Kind | Made from | What its release checks |
|---|---|---|
| A written answer (`generate_text`) | the person's own words, earlier released answers, their own notes | who asks, and that their permission still holds. Nobody checks the words themselves |
| Everything else (`ask`, document, graph, number and agent answers) | private data | also figures, citations, labels and the release ledger |

For the first kind, waiting for the end protects nothing that a check at every reading does not protect as well. For the second it does.

## Decision

1. **Only `generate_text`, only in the workspace's own chat, only on the default model** (Qwen4 on Ollama). Every other answer waits
   for its release, as before. MCP hosts and applications get finished results only.
2. **One switch, `PEL_STREAM_TEXT_ANSWERS`**: off by default, on in the owner's gateway service.
3. **Each reading is authorized like the finished result** (`GatewayService.live_text`): the person's own job, the live grant it was made
   under, the tool still permitted, no emergency stop. A refusal takes the words off the page. The first reading of each
   text is audited before anything leaves, and so is every refusal.
4. **Memory only.** The unfinished text lives in the gateway while the attempt runs (at most 32,000 characters). It is not written to a
   table, a log or an audit record. A browser keeps it only in the open page.
5. **The confined step stays closed.** It may now write lines of exactly `{"piece": "..."}` before its one result, only when asked to. Any
   other line makes its output invalid, and pieces count towards its output limit.
6. **The page asks; nothing is pushed.** While words arrive it asks every 0.3 seconds over the session it already has. Words pass through
   the same renderer as a finished answer: no HTML, no pictures, no followed links.

## Consequences

- A person may see words of an answer that then fails or is stopped. The finished job alone is the answer that is kept, spoken or used
  as context.
- The voice chat still speaks finished answers only.
- The `speed` choice (TensorRT-LLM) shows its answer whole: its adapter does not read the text in pieces.
- Another tool is added to `unfinished_text` only by a reviewed change, and never one that reads private data.
