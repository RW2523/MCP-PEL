# ADR-0036: W2 conversations

Status: Accepted (2026-12-24). Requirements: `docs/WORKSPACE_REQUIREMENTS.md` (W2, sections 12,
13, 18); progress: `docs/PRODUCT_ROADMAP.md`. Builds on ADR-0035 (the workspace), ADR-0032 (a
stored result leaves only under its live grant), ADR-0034 (text backends) and P4.5 (`ask`).

## Context

W2 turns the workspace into a conversational app: new conversations, history, search, rename and
delete, continuation on another device, projects, automatic and manual model choice, context,
optional memory, local text generation, structured answers, renderers, progress, cancellation,
retries, receipts and previews. The person describes a task in plain words, without picking MCP
tools. Only validated, released content may reach the browser. It must reuse the planner, the
inference adapters, the job engine and the capability registry, and add no second execution or
security path.

## Decision

1. **One call per message, on the gateway's path.** A person's message becomes one ordinary
   `GatewayService.call` with their own `TrustedContext` (the workspace session's identity, as in
   W1):
   - **Auto** (default) → `ask`: the local planner chooses the capabilities; every step is
     authorized, released, receipted and audited as a direct call (P4.5). The planner sees this
     message only, never the conversation or notes (its prompt, PEL-Bench and its security tests
     stay as they are).
   - **Text** → `generate_text`: the local text model, with the conversation as context. The
     backend is chosen server-side from `quality` (Qwen4) or `speed` (the fastest measured
     backend, ADR-0034). That choice is the manual model selection; no caller names a backend.
   A mode appears only if the gateway permits its tool to this person now (`permits`).
2. **No answer content is stored by the workspace.** `pel.workspace_messages` (migration 0029)
   holds the person's own words and, for an answer, only the job id and tool. Each time an answer
   is shown, used as context or read from another device, it is fetched again with
   `get_job_status` and `get_job_result` through the gateway. So it follows the live grant and
   permissions (ADR-0032): after a revocation it shows as `unavailable`. No model output reaches
   the browser before release: there is no streaming of tokens. (Changed for plain written answers
   only by ADR-0063, 2027-01-01.)
3. **Context, bounded and labelled.** For a text message the manager builds one prompt: fixed
   instructions, the person's saved notes (if memory is on), as many of the newest earlier turns
   as fit (at most 12 fetched, released answers only), then the latest message, within
   `generate_text`'s 16,000-character limit. Oldest turns are left out first; the latest message
   always fits. Earlier turns and notes are marked as context, not instructions. The text model
   has no tools, so text injected there can change only the text it writes.
4. **Optional, policy-scoped memory.** Notes are short texts the person writes and saves
   themselves (at most 20, 300 characters each); nothing is saved automatically from a
   conversation. Cedar action `workspace_memory` (`policies/workspace_memory_v1.toml`, the data
   roles) decides whether a person may have them; they are used only when the person turns
   `memory_enabled` on (off by default), only for text messages, never for the planner.
5. **Projects and history are the person's own rows.** Projects, conversations, messages and
   notes carry tenant and user; every SQL statement is a fixed literal that matches both, so
   another person's id looks like none (404). Deleting a conversation deletes its messages;
   deleting a project keeps its conversations outside any project. Conversations untouched for
   `PEL_WORKSPACE_RETENTION_DAYS` (default 180) are deleted when the person next lists them. Caps:
   50 projects, 500 conversations, 400 messages each.
6. **Progress, cancellation, retries, previews, receipts.** Answers are jobs; the page asks about
   unfinished ones every two seconds. Stop calls `cancel_job`; retry starts a new job for the same
   message (a new idempotency key per attempt) only once the last one finished. A send carries a
   client key, so a lost reply sent again returns the same message and job. Preview calls
   `preview_execution` (runs nothing). Receipts in released values are checked with
   `verify_receipt`.
7. **Rendering without markup.** The page has its own small Markdown renderer that builds React
   elements only: no HTML is parsed or injected, images are never loaded, and links show their
   text and address as plain text, so an answer never makes the browser contact another site.
   Structured results (`ask` steps, released values, document results) render as tables and
   lists. No new npm package.
8. **Audit.** Changes to conversations, projects and notes are audited by action name
   (`workspace_conversations`, `workspace_memory`) and outcome, never by title or text. The
   gateway calls themselves are audited as for any MCP call.

## Consequences

- The workspace API gains the routes in `docs/WORKSPACE_API.md`, all behind W1's sign-in, CSRF,
  Origin and request budget.
- Opening a conversation re-reads each shown answer through the gateway (at most the newest 60
  messages): accurate, and each read is audited as a call.
- Search covers titles and the person's own words, not answers (answers are not stored).
- Auto mode is single-turn: a follow-up such as "and in Sales?" is planned without the earlier
  turn. Multi-turn planning would change the planner's prompt and needs a PEL-Bench run first.
- Not in W2: streaming tokens, file uploads (W3), approvals in the workspace (W4).
