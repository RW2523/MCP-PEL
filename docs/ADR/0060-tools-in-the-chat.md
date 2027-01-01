# ADR-0060: Every permitted tool from the chat

- Status: accepted (2027-01-01)
- Requirements: owner request of 2027-01-01 ("in chat where I can query anything can use all the 81 tools from query and chat it self")
- Related: ADR-0036 (chat), ADR-0039 (relay), ADR-0044 (approvals), ADR-0047 (structured output). It adds no tool: the scope stays at 81

## Context

In the workspace a message could only start `ask` (the measured planner, 8 tools) or `generate_text`. Every other tool was on
its own screen or only reachable from an MCP host. A person wants to type what they need and see it done.

## Decision

1. **A third way to answer, `assistant`, and it is the default in the workspace.** A message makes two ordinary gateway calls,
   each under the person's own context:
   - *choose*: `generate_structured_output` with the local model. It gets the names, inputs and short descriptions of the tools
     this person may use now, short references to their own things (`F3A9C1`), their own words, and the names of tools used
     earlier in the conversation. It never gets a result, a file's content or a note.
   - *run*: the chosen tool, as a separate request that names the tool and its inputs.
2. **The model's answer is a suggestion, never authority.** `pel_core.workspace.assistant.read_choice` keeps only a tool that is
   visible to the person and inputs that fit its schema. Ids must be one of the references it was given. Anything else becomes an
   ordinary written answer, or an empty input that the person fills in. The gateway then decides the run like any other call:
   sign-in, grant, Cedar, effect permit, approval, release, ledger.
3. **What changes something waits for the person.** A tool runs without a further click only when it only reads, or is in the
   reviewed list `RUNS_DIRECTLY` (it makes a result for this person and nothing else). All others, and every tool added later,
   need `confirmed: true`, which the page sends only from the Run button under a form with the exact inputs. The server refuses
   without it (`409 confirmation_required`). One suggestion can run once.
4. **Approvals do not move.** A tool that needs the owner answers `approval_required` with the request's id. It is decided with
   `pelctl` or in the console, as before (ADR-0044). The workspace only shows it.
5. **The Tools menu** lists every permitted tool and opens a form made from the tool's own input schema. It is the same path without
   the model. Three tools keep their own button: attaching a file (`store_artifact`) and the voice session's start and stop.
6. **What is kept.** The person's words, the chosen tool, its inputs (at most 32,000 bytes) and the job's id. Never an answer. A tool
   that answers at once is shown once; opening the conversation later offers to run it again.
7. **Nothing runs because a page was opened.** The page runs a direct suggestion only for a message it sent itself in the last ten
   minutes.

## Limits

- One tool per message. Several steps in one go are the planner's and the workflows' work.
- The suggestion can be wrong. It is measured with `bench/chat_questions.toml` (`tools/chat_questions.py`), one or more questions
  for each of the 74 tools it may suggest. Results: `docs/BENCHMARKS.md`.
- It costs one short model call before each run, and the first one waits for the model to start.
- Applications (ADR-0045) do not get this mode: their list of routes is fixed in `CHAT_ROUTES`.

## Consequences

- Migration 0041: `workspace_messages` takes the mode `assistant`, any tool name, and `arguments`.
- `analyze_document` reads plain text files too: an attached `.txt` could otherwise not be read by any one tool. Same owner, label
  and release rules; no parser and no model.
- A new tool appears in the chat by itself, waits for a click by itself, and needs a question in `bench/chat_questions.toml`
  (`tests/unit/test_chat_questions.py` fails otherwise). Adding it to `RUNS_DIRECTLY` is a reviewed decision.
- Tests: `tests/unit/test_adr60_assistant.py`, `tests/services/test_adr60_chat_tools.py`, `console/tests/workspace.spec.ts`.
