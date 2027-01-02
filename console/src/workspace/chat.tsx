// Conversations (W2, ADR-0036). A person writes in plain words; the workspace API turns each
// message into one gateway call (ask, or generate_text with the conversation as context) and shows
// only what the gateway released for it, fetched again each time. Nothing here decides who may do
// what, and nothing is kept in the browser beyond this page's memory.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { api, describe, type ChatMessage, type ConversationSummary, type Mode, type Project, type Tool } from "./api";
import { Execution, ProposalCard, ToolMenu, ToolView, explain, inputsOf, nameOf, verifyReceipt, type Verified } from "./assist";
import { Structured } from "./data";
import { IN_THE_CHAT, takeDraft } from "./handoff";
import { Icon, Logo } from "./icons";
import { ToolForm } from "./form";
import { Markdown } from "./markdown";
import { follow } from "./tools";
import { accepted, storeFile } from "./upload";
import { Talk, type VoiceTools } from "./voice";

const SOON_MS = 400;
const SOON_FOR_MS = 12_000;
const LATER_MS = 2000;
const WRITING_MS = 300; // while an answer is being written in front of the person (ADR-0063)
const RUNNING = new Set(["queued", "running", "retry_wait", "cancel_requested"]);
const LIMITS: Record<Mode, number> = { assistant: 2000, auto: 2000, text: 8000 };
const MODE_WORDS: Record<Mode, string> = { assistant: "assistant", auto: "planner", text: "text model" };
const UNTITLED = "New conversation";
/** How an attached file is named in the person's own message; the Spark reads the same form. */
const FILE_NOTE = /\n?\[file: ([^\]=]{1,120}) = (art-[0-9a-f]{32})\]/g;
const RUN_LATER_MS = 10 * 60_000;
const STATE_WORDS: Record<string, string> = {
  queued: "Waiting for the Spark",
  running: "Working",
  model_start: "Starting the model, this can take a few minutes",
  retry_wait: "Retrying soon",
  cancel_requested: "Stopping",
  canceled: "Canceled",
  timed_out: "Ran out of time",
  failed: "Failed",
  succeeded: "Done",
  unavailable: "No longer available",
  not_kept: "This answer was shown once and is not stored",
};
const INTENT_WORDS: Record<string, string> = {
  private_aggregate: "private figure",
  capability_question: "about the tools",
  document_question: "your documents",
  text_task: "writing",
  image_question: "an image",
  general_question: "general question",
  graph_question: "your knowledge graphs",
  document_review: "summary or comparison",
  video_task: "video",
  audio_task: "sound",
  agent_task: "an agent",
  workflow_task: "a workflow",
  out_of_scope: "out of scope",
  not_permitted: "not permitted",
  unavailable_now: "not available now",
};

function newKey(): string {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return "wk" + Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function Pill({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "green" | "amber" | "red" | "indigo" }) {
  const tones = {
    slate: "bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-200",
    green: "bg-emerald-100 text-emerald-900 dark:bg-emerald-900/50 dark:text-emerald-200",
    amber: "bg-amber-100 text-amber-900 dark:bg-amber-900/50 dark:text-amber-200",
    red: "bg-rose-100 text-rose-900 dark:bg-rose-900/50 dark:text-rose-200",
    indigo: "bg-indigo-100 text-indigo-900 dark:bg-indigo-900/50 dark:text-indigo-200",
  };
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${tones[tone]}`}>{children}</span>;
}

const buttonStyle = "rounded-lg border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800";

function Receipt({ id }: { id: string }) {
  const [checked, setChecked] = useState<Verified | null>(null);
  const [error, setError] = useState<string | null>(null);
  const verify = () => verifyReceipt(id).then(setChecked, (e: unknown) => setError(describe(e)));
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <code className="text-xs">{id}</code>
      {checked === null ? (
        <button type="button" onClick={verify} className="text-xs text-indigo-700 underline dark:text-indigo-300">Verify signature</button>
      ) : checked.valid ? (
        <Pill tone="green">signature valid</Pill>
      ) : (
        <Pill tone="red">not valid: {checked.problem}</Pill>
      )}
      {error && <span className="text-xs text-rose-700">{error}</span>}
    </span>
  );
}

type Release = { status?: string; result?: unknown; release?: { format?: string; receipt_id?: string | null; policy_id?: string } };
type AskResult = {
  intent: string | null;
  answer: string | null;
  grounded: boolean;
  steps: { capability: string; outcome: string }[];
  releases: Release[];
  results?: { capability: string; output: Record<string, unknown> }[];
  capabilities: string[];
  started?: StartedJob[];
};
type StartedJob = { capability: string; state: "started" | "needs_approval"; job_id: string | null; review_id: string | null };
type TextResult = { text: string; model: string; completion_tokens: number; backend?: string };

function receiptOf(r: Release): string | null {
  const id = r.release?.receipt_id;
  return typeof id === "string" ? id : null;
}

/** Long work an answer started (ADR-0058): the person's own job, followed only when they ask. */
function StartedView({ job }: { job: StartedJob }) {
  const [state, setState] = useState<string | null>(null);
  const [result, setResult] = useState<unknown>(null);
  const [error, setError] = useState<string | null>(null);
  const what = job.capability.replaceAll("_", " ");
  if (job.job_id === null) {
    return <p className="text-sm">{what}: waits for the owner's approval{job.review_id ? <> (request <code className="text-xs">{job.review_id}</code>)</> : null}. Nothing has started.</p>;
  }
  const id = job.job_id;
  const open = () => {
    setError(null); setState("queued");
    follow<unknown>({ job_id: id, state: "queued" }, setState).then(setResult, (e: unknown) => setError(describe(e))).finally(() => setState(null));
  };
  const file = typeof result === "object" && result !== null && "artifact_id" in result;
  return (
    <div className="text-sm">
      <p className="flex flex-wrap items-center gap-2">{what}: started
        {result === null && <button type="button" className={buttonStyle} disabled={state !== null} onClick={open}>{state ? `${STATE_WORDS[state] ?? state}…` : "Show the result here"}</button>}
      </p>
      {error && <p role="status">{error}</p>}
      {file ? <ToolView name={job.capability} result={result as Record<string, unknown>} /> : result !== null && <Structured value={result} />}
    </div>
  );
}

function AskView({ result }: { result: AskResult }) {
  const outputs = result.results ?? [];
  return (
    <div className="space-y-3">
      {result.answer && <Markdown text={result.answer} />}
      {outputs.map((o, i) =>
        typeof o.output.text === "string" ? (
          <Markdown key={i} text={o.output.text} />
        ) : (
          <div key={i} className="rounded-xl border border-slate-200 p-2 dark:border-slate-700">
            <p className="mb-1 text-xs font-semibold">{o.capability.replaceAll("_", " ")}</p>
            <Structured value={o.output} />
          </div>
        ),
      )}
      {(result.started ?? []).length > 0 && (
        <div role="group" aria-label="Started work" className="space-y-2 rounded-xl border border-slate-200 p-2 dark:border-slate-700">
          {(result.started ?? []).map((job, i) => <StartedView key={i} job={job} />)}
        </div>
      )}
      {result.releases.length > 0 && (
        <div className="rounded-xl border border-slate-200 p-2 dark:border-slate-700">
          <p className="mb-1 text-xs font-semibold">Released values</p>
          <ul className="space-y-1 text-sm">
            {result.releases.map((r, i) => {
              const receipt = receiptOf(r);
              return (
                <li key={i} className="flex flex-wrap items-center gap-2">
                  <Structured value={r.result ?? r} />
                  {receipt && <Receipt id={receipt} />}
                </li>
              );
            })}
          </ul>
        </div>
      )}
      {!result.answer && outputs.length === 0 && result.releases.length === 0 && result.capabilities.length > 0 && (
        <div>
          <p className="text-sm">Tools that can help:</p>
          <p className="mt-1 flex flex-wrap gap-1">{result.capabilities.map((c) => <Pill key={c}>{c}</Pill>)}</p>
        </div>
      )}
      <p className="flex flex-wrap gap-1 text-xs text-slate-500 dark:text-slate-400">
        {result.intent && <Pill tone="indigo">{INTENT_WORDS[result.intent] ?? result.intent}</Pill>}
        {result.answer && (result.grounded ? <Pill tone="green">numbers checked</Pill> : <Pill>not checked</Pill>)}
        {result.steps.map((s, i) => (
          <Pill key={i} tone={s.outcome === "succeeded" ? "slate" : "amber"}>
            {s.capability}: {s.outcome === "succeeded" ? "ok" : s.outcome.toLowerCase().replaceAll("_", " ")}
          </Pill>
        ))}
      </p>
    </div>
  );
}

/** Between the last word and the finished answer there is a moment without text: keep what was shown.
 *  A refusal is a state of its own, so a withdrawn answer never stays on the page this way. */
function stillWriting(was: ChatMessage, fresh: ChatMessage): ChatMessage {
  return fresh.partial === undefined && was.partial !== undefined && fresh.state === "running" && fresh.attempts === was.attempts
    ? { ...fresh, partial: was.partial } : fresh;
}

/** An answer while the model writes it: new words flow in between two questions to the Spark. */
function Writing({ text }: { text: string }) {
  const calm = useMemo(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);
  const [count, setCount] = useState(0);
  const length = text.length;
  useEffect(() => {
    if (calm || count >= length) return;
    const t = window.setTimeout(() => setCount((c) => Math.min(length, c + Math.max(2, Math.ceil((length - c) / 8)))), 40);
    return () => window.clearTimeout(t);
  }, [calm, count, length]);
  return <div data-writing aria-busy="true" className="mt-2"><Markdown text={calm ? text : text.slice(0, count)} /></div>;
}

function TextView({ result }: { result: TextResult }) {
  return (
    <div>
      <Markdown text={result.text} />
      <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
        {result.model}
        {result.backend ? ` on ${result.backend}` : ""} · {result.completion_tokens} tokens
      </p>
    </div>
  );
}

/** What the chat can do with a message of its own; each asks the Spark. */
type Actions = {
  cancel: (m: ChatMessage) => void; retry: (m: ChatMessage) => void;
  run: (m: ChatMessage, tool: string, args: Record<string, unknown>, confirmed: boolean) => Promise<void>;
};

function Answer({ message, tools, actions, chosen, onChoose }: { message: ChatMessage; tools: Map<string, Tool>; actions: Actions; chosen: boolean; onChoose: () => void }) {
  const state = message.state ?? "queued";
  const running = RUNNING.has(state);
  const started = useMemo(() => Date.parse(message.created_at), [message.created_at]);
  const [now, setNow] = useState(Date.now());
  const [changing, setChanging] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [running]);
  const result = message.result as Record<string, unknown> | undefined;
  const choice = message.step === "choice";
  const wrote = message.tool === "generate_text" && Object.keys(message.arguments ?? {}).length === 0;
  const about = message.step === "run" && !wrote ? tools.get(message.tool ?? "") : undefined;
  const again = (args: Record<string, unknown>, confirmed: boolean) => actions.run(message, wrote ? "talk" : message.tool ?? "", args, confirmed);
  const waits = choice && !running && state === "succeeded" && message.proposal !== undefined;
  const inputs = inputsOf(message.arguments);
  const wish = typeof message.arguments?.prompt === "string" ? message.arguments.prompt : undefined; // what a made picture shows
  return (
    <article aria-label="Answer" data-message className={`flex gap-3 rounded-2xl border bg-white p-4 dark:bg-slate-900 ${chosen ? "border-indigo-300 dark:border-indigo-800" : "border-slate-200 dark:border-slate-800"}`}>
      <span className="hidden h-9 w-9 shrink-0 items-center justify-center rounded-full bg-indigo-700 text-white sm:flex"><Logo className="h-5 w-5" /></span>
      <div className="min-w-0 flex-1">
        <p className="mb-1 flex flex-wrap items-center gap-x-2 text-sm"><strong>MCP-PEL</strong><span className="text-xs text-slate-500">{clockOf(message.created_at)}</span>
          {about && <Pill tone="indigo">{nameOf(about.name)}</Pill>}</p>
        {about && inputs && <p className="mb-2 break-words text-xs text-slate-500 dark:text-slate-400">{inputs}</p>}
        {running && (
          <p role="status" className="flex flex-wrap items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
            <span className="animate-spin inline-block h-3 w-3 rounded-full border-2 border-indigo-500 border-t-transparent" aria-hidden="true" />
            {choice && state === "running" && !message.waiting_for ? "Choosing the right tool" : message.partial ? "Writing" : STATE_WORDS[message.waiting_for ?? state] ?? state}… {Math.max(0, Math.floor((now - started) / 1000))} s
            {state !== "cancel_requested" && <button type="button" onClick={() => actions.cancel(message)} className={buttonStyle}>Stop</button>}
          </p>
        )}
        {running && message.partial && <Writing text={message.partial} />}
        {waits && message.proposal && (message.proposal.runs_directly
          ? <p className="flex flex-wrap items-center gap-2 text-sm">{message.proposal.tool === "talk" ? "Ready to write an answer." : `Ready: ${nameOf(message.proposal.tool)}.`}
              <button type="button" className={buttonStyle} onClick={() => void actions.run(message, message.proposal?.tool ?? "talk", message.proposal?.arguments ?? {}, false).catch((e: unknown) => setError(explain(e)))}>Run</button></p>
          : <ProposalCard proposal={message.proposal} tools={tools} onRun={(name, args) => actions.run(message, name, args, true)} />)}
        {!choice && state === "succeeded" && result && (
          message.tool === "ask" ? <AskView result={result as unknown as AskResult} />
            : about ? <ToolView name={about.name} result={result} about={wish} />
              : "text" in result ? <TextView result={result as unknown as TextResult} /> : message.step === "run" ? <ToolView name={message.tool ?? ""} result={result} about={wish} /> : <AskView result={result as unknown as AskResult} />)}
        {state === "unavailable" && (
          <p className="text-sm text-slate-600 dark:text-slate-300">This answer is no longer available under your current access (for example, your grant ended).</p>
        )}
        {!running && state !== "succeeded" && state !== "unavailable" && (
          <p className="text-sm text-slate-600 dark:text-slate-300">{STATE_WORDS[state] ?? state}{message.error_code ? ` (${message.error_code.replaceAll("_", " ")})` : ""}.</p>
        )}
        {error && <p role="alert" className="mt-2 text-sm text-rose-800 dark:text-rose-200">{error}</p>}
        {changing && about && (
          <div className="mt-3 rounded-xl border border-slate-200 p-3 dark:border-slate-700">
            <ToolForm about={about} initial={message.arguments} action="Run" busy={false} onCancel={() => setChanging(false)}
              onRun={(args) => { setError(null); again(args, true).then(() => setChanging(false), (e: unknown) => setError(explain(e))); }} />
          </div>
        )}
        {!running && !waits && (
          <div className="mt-3 flex flex-wrap gap-2">
            {about ? (
              <button type="button" className={buttonStyle} onClick={() => setChanging((c) => !c)}>Run again</button>
            ) : wrote && message.step === "run" ? (
              <button type="button" className={buttonStyle} onClick={() => { setError(null); again({}, false).catch((e: unknown) => setError(explain(e))); }}>Ask again</button>
            ) : (
              <button type="button" onClick={() => actions.retry(message)} className={buttonStyle}>{state === "succeeded" ? "Ask again" : "Retry"}</button>
            )}
            {!choice && <button type="button" aria-pressed={chosen} onClick={onChoose} className={buttonStyle}>How it ran</button>}
          </div>
        )}
      </div>
    </article>
  );
}

function clockOf(iso: string): string {
  const at = new Date(iso);
  const time = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return at.toDateString() === new Date().toDateString() ? `Today ${time}` : `${at.toLocaleDateString()} ${time}`;
}

/** The person's own words, with each attached file as a chip. */
function Said({ message }: { message: ChatMessage }) {
  const body = message.body ?? "";
  const files = [...body.matchAll(FILE_NOTE)].map((m) => m[1] ?? "file");
  const words = body.replace(FILE_NOTE, "").trim();
  const picked = /^\/([a-z][a-z0-9_]+)$/.exec(words)?.[1];
  return (
    <div data-message className="rounded-2xl bg-slate-100 p-4 dark:bg-slate-800/60">
      <p className="mb-1 flex items-center gap-2 text-sm"><strong>You</strong><span className="text-xs text-slate-500">{clockOf(message.created_at)}</span>
        <span className="text-xs text-slate-500">{MODE_WORDS[message.mode]}</span></p>
      <p className="whitespace-pre-wrap break-words text-sm">{picked ? `Use the tool: ${nameOf(picked)}` : words}</p>
      {files.length > 0 && <p className="mt-2 flex flex-wrap gap-2">{files.map((f, i) => <FileChip key={i} name={f} />)}</p>}
    </div>
  );
}

function FileChip({ name, onRemove }: { name: string; onRemove?: () => void }) {
  return (
    <span className="inline-flex max-w-full items-center gap-2 rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs dark:border-slate-700 dark:bg-slate-900">
      <Icon name="file" className="h-4 w-4 text-rose-700 dark:text-rose-300" /><span className="truncate">{name}</span>
      {onRemove && <button type="button" aria-label={`Remove ${name}`} onClick={onRemove}><Icon name="close" className="h-3.5 w-3.5" /></button>}
    </span>
  );
}

/** First questions for an empty conversation: only for tools this person may use. */
const IDEAS: [string, string][] = [
  ["get_my_permissions", "What am I allowed to do here?"],
  ["compute_privately", "What is the average salary in engineering?"],
  ["answer_from_documents", "What do my documents say about travel costs?"],
  ["generate_image", "Create a picture of a paper boat on a calm lake"],
  ["summarize_documents", "Summarise my documents"],
  ["get_system_status", "Is everything working?"],
];

/** What a finished answer says aloud: only text the page already shows for it. */
function wordsOf(m: ChatMessage): string {
  if (m.step === "choice" && m.proposal) return "Please check the card on the screen. Nothing has run yet.";
  if (m.state !== "succeeded") return m.state === "canceled" ? "" : "That did not work. The details are on the screen.";
  const result = m.result as Partial<AskResult & TextResult> | undefined;
  if (typeof result?.text === "string") return result.text;
  if (typeof result?.answer === "string") return result.answer;
  const seen = (m.result as { caption?: unknown } | undefined)?.caption;
  if (typeof seen === "string") return seen;
  const texts = (result?.results ?? []).map((r) => r.output.text).filter((t): t is string => typeof t === "string");
  return texts.length > 0 ? texts.join("\n") : "The result is on the screen.";
}

// --- the conversation ---------------------------------------------------------------------

type Shown = { id: string; title: string; project_id: string | null; messages: ChatMessage[]; earlier: number };
type Preview = { permitted: boolean; approval: string | null; advice: string | null; runs_as_job: boolean | null; arguments_valid: boolean | null };

/** ``fresh`` is the newest part of the conversation; older messages already shown stay above it,
 * unless some between the two were never loaded. */
function withOlder(shown: Shown | null, fresh: Shown): Shown {
  const first = fresh.messages[0]?.seq;
  if (shown === null || first === undefined || !shown.messages.some((m) => m.seq >= first - 1)) return fresh;
  const known = new Set(fresh.messages.map((m) => m.id));
  const older = shown.messages.filter((m) => m.seq < first && !known.has(m.id));
  return older.length === 0 ? fresh : { ...fresh, messages: [...older, ...fresh.messages], earlier: shown.earlier };
}

function Conversation({ id, modes, preference, projects, voice, tools, onChanged, onDeleted }: {
  id: string; voice: VoiceTools | null; tools: Tool[]; modes: Mode[]; preference: "quality" | "speed"; projects: Project[];
  onChanged: () => void; onDeleted: () => void;
}) {
  const [shown, setShown] = useState<Shown | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState(takeDraft);
  const byName = useMemo(() => new Map(tools.map((t) => [t.name, t])), [tools]);
  const [menu, setMenu] = useState(false);
  const [files, setFiles] = useState<{ id: string; name: string }[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [panel, setPanel] = useState(() => window.matchMedia("(min-width: 1280px)").matches);
  const [looking, setLooking] = useState<string | null>(null);
  const picker = useRef<HTMLInputElement | null>(null);
  const [mode, setMode] = useState<Mode>(modes[0] ?? "auto");
  const [speed, setSpeed] = useState<"quality" | "speed">(preference);
  const [sending, setSending] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [renaming, setRenaming] = useState<string | null>(null);
  const end = useRef<HTMLDivElement | null>(null);

  const load = useCallback(() => {
    api.get<Shown>(`conversations/${id}`).then((s) => { setShown((old) => withOlder(old, s)); setError(null); }, (e: unknown) => setError(describe(e)));
  }, [id]);
  useEffect(load, [load]);
  useEffect(() => {
    setSpeed(preference);
  }, [preference]);
  const waiting = shown?.messages.at(-1)?.proposal !== undefined; // a card that needs a click is brought into view
  useEffect(() => {
    // a block body on purpose: newer browsers return a Promise from scroll methods, and an
    // effect must return nothing or a cleanup function
    void end.current?.scrollIntoView?.({ block: "end" });
  }, [shown?.messages.at(-1)?.id, waiting]);

  // Older messages go in above what the person is reading, which stays where it is on the screen.
  const [loadingOlder, setLoadingOlder] = useState(false);
  const list = useRef<HTMLDivElement | null>(null);
  const held = useRef<{ message: Element; top: number } | null>(null);
  const older = () => {
    const first = shown?.messages[0]?.seq;
    if (first === undefined || loadingOlder) return;
    setLoadingOlder(true);
    setError(null);
    api.get<Shown>(`conversations/${id}?before=${first}`).then(
      (more) => {
        const message = list.current?.querySelector("[data-message]") ?? null;
        held.current = more.messages.length === 0 ? null : message && { message, top: message.getBoundingClientRect().top };
        setShown((s) => {
          if (s === null) return s;
          const known = new Set(s.messages.map((m) => m.id));
          return { ...s, earlier: more.earlier, messages: [...more.messages.filter((m) => !known.has(m.id)), ...s.messages] };
        });
      },
      (e: unknown) => setError(describe(e)),
    ).finally(() => setLoadingOlder(false));
  };
  const firstShown = shown?.messages[0]?.id;
  useLayoutEffect(() => {
    const was = held.current;
    held.current = null;
    if (was === null) return;
    const hold = () => window.scrollBy(0, was.message.getBoundingClientRect().top - was.top);
    hold();
    const frame = window.requestAnimationFrame(hold); // the browser may have moved the page as well
    return () => window.cancelAnimationFrame(frame);
  }, [firstShown]);

  // Progress: only unfinished answers are asked about again, soon at first (most take a few seconds).
  const pending = (shown?.messages ?? []).filter((m) => m.role === "assistant" && RUNNING.has(m.state ?? "queued")).map((m) => m.id);
  const pendingKey = pending.join(",");

  // While an answer grows, and shortly after (a picture still loads), the page stays at its end, unless the
  // person has scrolled up to read something else.
  const growing = useRef(0);
  if (pending.length > 0) growing.current = Infinity;
  else if (growing.current === Infinity) growing.current = Date.now() + 5_000;
  const openId = shown?.id;
  useEffect(() => {
    const grown = list.current;
    if (grown === null) return;
    let atEnd = true;
    const look = () => { atEnd = document.documentElement.scrollHeight - window.innerHeight - window.scrollY < 80; };
    const follow = new ResizeObserver(() => {
      if (atEnd && Date.now() < growing.current) window.scrollTo(0, document.documentElement.scrollHeight);
    });
    look();
    window.addEventListener("scroll", look, { passive: true });
    follow.observe(grown);
    return () => { follow.disconnect(); window.removeEventListener("scroll", look); };
  }, [openId]);
  useEffect(() => {
    if (!pendingKey) return;
    const began = Date.now();
    let timer = 0;
    let left = false;
    let writing = false;
    const ask = async () => {
      writing = false;
      await Promise.all(pendingKey.split(",").map((mid) => api.get<ChatMessage>(`answers/${mid}`, { background: true }).then(
        (fresh) => {
          if (fresh.partial !== undefined) writing = true;
          if (!left) setShown((s) => (s ? { ...s, messages: s.messages.map((m) => (m.id === mid ? stillWriting(m, fresh) : m)) } : s));
        },
        () => undefined,
      )));
      if (!left) next(); // never a second question before the first is answered
    };
    const next = () => { timer = window.setTimeout(() => void ask(), writing ? WRITING_MS : Date.now() - began < SOON_FOR_MS ? SOON_MS : LATER_MS); };
    next();
    return () => { left = true; window.clearTimeout(timer); };
  }, [pendingKey]);

  // W6: a send whose reply was lost (a dropped connection) is sent again with the same key, so
  // the server answers with the message it already has instead of starting a second job.
  const attempt = useRef<{ key: string; sent: string } | null>(null);
  const [aloud, setAloud] = useState<string | null>(null); // the answer to speak when it is ready
  const mine = useRef(new Set<string>()); // choosing steps this page itself asked for
  const send = (words?: string) => {
    const typed = (words ?? draft).trim();
    const body = typed && files.length > 0 ? `${typed}${files.map((f) => `\n[file: ${f.name} = ${f.id}]`).join("")}` : typed;
    if (sending && words !== undefined) setDraft((d) => (d ? `${d} ${words}` : words)); // never lost
    if (!body || sending) return;
    setSending(true);
    setPreview(null);
    const preference = mode === "text" ? speed : undefined;
    const what = JSON.stringify([id, body, mode, preference ?? null]);
    if (attempt.current?.sent !== what) attempt.current = { key: newKey(), sent: what };
    api.post<{ message: ChatMessage; answer: ChatMessage }>(`conversations/${id}/messages`, {
      body, mode, preference, client_key: attempt.current.key,
    }).then(
      (sent) => {
        attempt.current = null;
        setFiles([]);
        setNote(null);
        setLooking(null);
        mine.current.add(sent.answer.id);
        if (words === undefined) setDraft("");
        else setAloud(sent.answer.id);
        if (shown?.title === UNTITLED && shown.messages.length === 0) {
          const title = typed.split("\n")[0]?.slice(0, 60) ?? UNTITLED;
          api.patch(`conversations/${id}`, { title }).then(() => { setShown((s) => (s ? { ...s, title } : s)); onChanged(); }, () => undefined);
        }
        setShown((s) => (s ? { ...s, messages: [...s.messages.filter((m) => m.id !== sent.message.id), sent.message, sent.answer] } : s));
        onChanged();
      },
      (e: unknown) => { setError(describe(e)); if (words !== undefined) setDraft((d) => (d ? d : words)); },
    ).finally(() => setSending(false));
  };
  // Tools in the chat (ADR-0060): running a suggestion is a second request, decided by the gateway.
  const add = (sent: { message?: ChatMessage; answer: ChatMessage }, over?: string) => {
    setLooking(null);
    setShown((s) => {
      if (s === null) return s;
      const fresh = [sent.message, sent.answer].filter((m): m is ChatMessage => m !== undefined);
      const ids = new Set(fresh.map((m) => m.id));
      const kept = s.messages.filter((m) => !ids.has(m.id) || m.role === "user").map((m) => (m.id === over ? { ...m, superseded: true } : m));
      return { ...s, messages: [...kept, ...fresh.filter((m) => m.role !== "user" || !kept.some((k) => k.id === m.id))] };
    });
  };
  const runTool = async (m: ChatMessage, name: string, args: Record<string, unknown>, confirmed: boolean) => {
    IN_THE_CHAT.add(name);
    const sent = await api.post<{ message: ChatMessage; answer: ChatMessage }>(`answers/${m.id}/run`, { tool: name, arguments: args, confirmed });
    setAloud((a) => (a === m.id ? sent.answer.id : a));
    add(sent, m.step === "choice" ? m.id : undefined);
  };
  const useTool = async (about: Tool, args: Record<string, unknown>) => {
    IN_THE_CHAT.add(about.name);
    add(await api.post<{ message: ChatMessage; answer: ChatMessage }>(`conversations/${id}/tools`, { tool: about.name, arguments: args, confirmed: true, client_key: newKey() }));
  };
  // A suggestion that only reads, or only makes something for this person, runs at once; but only
  // for a message sent from this page just now, never because an old conversation was opened.
  const ready = shown?.messages.find((m) => m.step === "choice" && m.state === "succeeded" && m.proposal?.runs_directly && !m.superseded
    && mine.current.has(m.id) && Date.now() - Date.parse(m.created_at) < RUN_LATER_MS);
  useEffect(() => {
    if (!ready?.proposal) return;
    mine.current.delete(ready.id);
    runTool(ready, ready.proposal.tool, ready.proposal.arguments, false).catch((e: unknown) => setError(explain(e)));
  }, [ready?.id]);
  const attach = async (file: File | undefined) => {
    if (!file) return;
    const kept = await storeFile(file, "L2", { sound: byName.has("transcribe_audio"), video: byName.has("process_video") }, setNote);
    if (kept) setFiles((f) => [...f, { id: kept.artifact_id, name: file.name.replace(/[\]=\n\r]/g, " ").slice(-100) }]);
  };
  // Spoken words become an ordinary message (ADR-0050): the same request a typed one makes.
  const latestSend = useRef(send);
  latestSend.current = send;
  const heard = useCallback((words: string, now: boolean) => {
    if (now) latestSend.current(words.slice(0, 2000));
    else setDraft((d) => (d ? `${d} ${words}` : words).slice(0, 2000));
  }, []);
  const answered = shown?.messages.find((m) => m.id === aloud && !RUNNING.has(m.state ?? "queued") && !m.superseded && !(m.step === "choice" && m.proposal?.runs_directly));
  const say = useMemo(() => (answered ? { key: answered.id, text: wordsOf(answered) } : null), [answered]);
  const showPreview = () =>
    api.post<Preview>("preview", { body: draft, mode, preference: mode === "text" ? speed : undefined }).then(setPreview, (e: unknown) => setError(describe(e)));
  const cancel = (mid: string) =>
    api.post<ChatMessage>(`answers/${mid}/cancel`, {}).then(
      (c) => setShown((s) => (s ? { ...s, messages: s.messages.map((m) => (m.id === mid ? { ...m, ...c } : m)) } : s)),
      (e: unknown) => setError(describe(e)),
    );
  const retry = (mid: string) =>
    api.post<{ answer: ChatMessage }>(`messages/${mid}/retry`, { preference: speed }).then(
      (r) => { mine.current.add(r.answer.id); add({ answer: r.answer }); },
      (e: unknown) => setError(describe(e)),
    );
  const fetchPatch = (body: Record<string, unknown>) =>
    api.patch(`conversations/${id}`, body).then(() => { setRenaming(null); load(); onChanged(); }, (e: unknown) => setError(describe(e)));
  const rename = () => {
    const title = renaming?.trim();
    if (!title) {
      setRenaming(null);
      return;
    }
    void fetchPatch({ title });
  };
  const remove = () => {
    if (!window.confirm("Delete this conversation and its messages? This cannot be undone.")) return;
    api.remove(`conversations/${id}`).then(onDeleted, (e: unknown) => setError(describe(e)));
  };

  if (shown === null) return error ? <p role="alert" className="text-sm">{error}</p> : <p>Loading…</p>;
  const limit = LIMITS[mode];
  const visible = shown.messages.filter((m) => !m.superseded);
  const inspected = visible.find((m) => m.id === looking) ?? visible.filter((m) => m.role === "assistant").at(-1) ?? null;
  const actions: Actions = { cancel: (m) => void cancel(m.id), retry: (m) => void retry(m.id), run: runTool };
  const ideas = mode === "assistant" ? IDEAS.filter(([name]) => byName.has(name)).slice(0, 4) : [];
  const iconButton = "rounded-lg p-2 text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800";
  return (
    <div className={panel ? "gap-4 xl:grid xl:grid-cols-[minmax(0,1fr)_20rem]" : ""}>
      <div className="flex min-h-[calc(100vh-9rem)] min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          {renaming === null ? (
            <h2 className="min-w-0 flex-1 truncate text-2xl font-bold tracking-tight">{shown.title}</h2>
          ) : (
            <input aria-label="Conversation title" value={renaming} maxLength={120} onChange={(e) => setRenaming(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && rename()} className="min-w-0 flex-1 rounded-lg border border-slate-300 px-2 py-1 text-lg dark:border-slate-700 dark:bg-slate-900" />
          )}
          <label className="text-sm">
            <span className="sr-only">Project</span>
            <select aria-label="Project" value={shown.project_id ?? ""} onChange={(e) => fetchPatch(e.target.value ? { project_id: e.target.value } : { clear_project: true })}
              className="max-w-44 rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900">
              <option value="">No project</option>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </label>
          {renaming === null ? (
            <button type="button" className={buttonStyle} onClick={() => setRenaming(shown.title)}>Rename</button>
          ) : (
            <button type="button" className={buttonStyle} onClick={rename}>Save title</button>
          )}
          <button type="button" className={`${buttonStyle} text-rose-800 dark:text-rose-200`} onClick={remove}>Delete</button>
          {!panel && <button type="button" className={buttonStyle} onClick={() => setPanel(true)}>Execution</button>}
        </div>
        {error && <p role="alert" className="rounded-xl border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100">{error}</p>}
        {shown.earlier > 0 && (
          <p className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
            {shown.earlier === 1 ? "1 earlier message is not shown." : `${shown.earlier} earlier messages are not shown.`}
            <button type="button" className={buttonStyle} onClick={older} disabled={loadingOlder}>{loadingOlder ? "Loading…" : "Show older messages"}</button>
          </p>
        )}
        <div ref={list} className="flex-1 space-y-3" aria-live={loadingOlder ? "off" : "polite"}>
          {shown.messages.length === 0 && (
            <div className="mx-auto max-w-2xl py-8 text-center">
              <span className="mx-auto mb-3 flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-700 text-white"><Logo /></span>
              <p className="text-lg font-semibold">What do you need?</p>
              <p className="mx-auto mt-1 max-w-lg text-sm text-slate-600 dark:text-slate-300">Ask in plain words. MCP-PEL picks one of your {tools.length || ""} tools, runs it on this Spark and shows only what is released to you. Anything that changes something waits for your click.</p>
              {ideas.length > 0 && (
                <ul aria-label="Ideas" className="mt-5 grid gap-2 text-left sm:grid-cols-2">
                  {ideas.map(([name, words]) => <li key={name}><button type="button" disabled={sending} onClick={() => setDraft(words)} className="h-full w-full rounded-xl border border-slate-200 bg-white px-4 py-3 text-left text-sm hover:border-indigo-400 dark:border-slate-700 dark:bg-slate-900">{words}</button></li>)}
                </ul>
              )}
            </div>
          )}
          {visible.map((m) =>
            m.role === "user" ? <Said key={m.id} message={m} /> : (
              <Answer key={m.id} message={m} tools={byName} actions={actions} chosen={panel && inspected?.id === m.id} onChoose={() => { setLooking(m.id); setPanel(true); }} />
            ),
          )}
          <div ref={end} className="scroll-mb-64" />
        </div>
        <div className="sticky bottom-14 -mx-1 bg-slate-50 px-1 pb-3 md:bottom-0 dark:bg-slate-950">
          {menu && <ToolMenu tools={tools} onRun={useTool} onAttach={() => picker.current?.click()} onClose={() => setMenu(false)} />}
          <div className="rounded-2xl border border-slate-300 bg-white p-3 shadow-lg shadow-slate-900/5 dark:border-slate-700 dark:bg-slate-900">
            {files.length > 0 && <p aria-label="Attached files" className="mb-2 flex flex-wrap gap-2">{files.map((f) => <FileChip key={f.id} name={f.name} onRemove={() => setFiles((all) => all.filter((x) => x.id !== f.id))} />)}</p>}
            <label className="block">
              <span className="sr-only">Message</span>
              <textarea value={draft} maxLength={limit} rows={2} placeholder="Ask anything, or describe a task…"
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }}
                className="w-full resize-y bg-transparent px-1 py-1 text-sm outline-none" />
            </label>
            <div className="mt-1 flex flex-wrap items-center gap-1 sm:gap-2">
              {byName.has("store_artifact") && (
                <>
                  <button type="button" aria-label="Attach a file" title="Attach a file (stored privately, label L2)" className={iconButton} onClick={() => picker.current?.click()}><Icon name="attach" /></button>
                  <input ref={picker} type="file" aria-label="File to attach" className="hidden" accept={accepted(byName.has("transcribe_audio"), byName.has("process_video"))}
                    onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ""; void attach(file); }} />
                </>
              )}
              {byName.has("start_vision_session") && <a href="#/live" aria-label="Live camera" title="Live camera" className={iconButton}><Icon name="camera" /></a>}
              {tools.length > 0 && modes.includes("assistant") && (
                <button type="button" aria-expanded={menu} className={`${buttonStyle} inline-flex items-center gap-1.5 py-1.5`} onClick={() => setMenu((m) => !m)}><Icon name="tools" className="h-4 w-4" />Tools</button>
              )}
              {modes.length > 1 && (
                <label className="text-sm">
                  <span className="sr-only">How to answer</span>
                  <select aria-label="How to answer" value={mode} onChange={(e) => setMode(e.target.value as Mode)}
                    className="max-w-40 rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900">
                    {modes.includes("assistant") && <option value="assistant">Assistant · Qwen4</option>}
                    {modes.includes("auto") && <option value="auto">Planner: several steps (slow start)</option>}
                    {modes.includes("text") && <option value="text">Text model with this conversation</option>}
                  </select>
                </label>
              )}
              {mode === "text" && (
                <label className="text-sm">
                  <span className="sr-only">Model</span>
                  <select aria-label="Model" value={speed} onChange={(e) => setSpeed(e.target.value as "quality" | "speed")}
                    className="rounded-lg border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900">
                    <option value="quality">Best quality (Qwen4)</option>
                    <option value="speed">Fastest measured backend</option>
                  </select>
                </label>
              )}
              {draft.length > limit * 0.8 && <span className="text-xs text-slate-500">{draft.length}/{limit}</span>}
              <span className="flex-1" />
              <button type="button" onClick={showPreview} className="rounded-lg px-2 py-1.5 text-sm text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-800">Preview</button>
              <button type="button" onClick={() => send()} disabled={sending || !draft.trim()}
                className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50">
                <Icon name="send" className="h-4 w-4" />{sending ? "Sending…" : "Send"}
              </button>
            </div>
            {note && <p role="status" className="mt-2 text-xs text-slate-600 dark:text-slate-300">{note}</p>}
            {voice && <Talk voice={voice} onWords={heard} say={say} />}
            {preview && (
              <p role="status" className="mt-2 text-xs text-slate-600 dark:text-slate-300">
                {preview.permitted ? "You may run this." : "You may not run this."}
                {preview.runs_as_job ? " It runs as a background job you can stop." : ""}
                {preview.approval && preview.approval !== "not_needed" ? " It needs an approval." : ""}
                {preview.advice === "expect_cold_start" ? " The model has to start first (a few minutes)." : ""}
                {preview.advice === "expect_wait" ? " Expect a short wait." : ""}
                {preview.arguments_valid === false ? " The message does not fit this tool." : ""}
                {" Nothing has run."}
              </p>
            )}
          </div>
        </div>
      </div>
      {panel && <div className="mt-4 xl:mt-0"><Execution answer={inspected} renderReceipt={(rid) => <Receipt id={rid} />} onClose={() => setPanel(false)} /></div>}
    </div>
  );
}

// --- the section --------------------------------------------------------------------------

type Listing = { conversations: ConversationSummary[]; projects: Project[]; modes: Mode[]; memory_allowed: boolean; retention_days: number };

function chosenFromHash(): string | null {
  const m = /^#\/chat\/([0-9a-f-]{36})$/.exec(window.location.hash);
  return m?.[1] ?? null;
}

export function Chat({ preference, voice, tools }: { preference: "quality" | "speed"; voice: VoiceTools | null; tools: Tool[] }) {
  const [listing, setListing] = useState<Listing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [project, setProject] = useState("");
  const [chosen, setChosen] = useState<string | null>(chosenFromHash());
  const [newProject, setNewProject] = useState("");

  const load = useCallback(() => {
    const params = new URLSearchParams();
    if (query.trim()) params.set("q", query.trim());
    if (project) params.set("project", project);
    const suffix = params.toString() ? `?${params}` : "";
    api.get<Listing>(`conversations${suffix}`).then(setListing, (e: unknown) => setError(describe(e)));
  }, [query, project]);
  useEffect(() => {
    const t = window.setTimeout(load, 200);
    return () => window.clearTimeout(t);
  }, [load]);
  useEffect(() => {
    const onHash = () => setChosen(chosenFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const open = (cid: string | null) => {
    window.location.hash = cid ? `#/chat/${cid}` : "#/chat";
    setChosen(cid);
  };
  const create = () =>
    api.post<{ id: string }>("conversations", project ? { project_id: project } : {}).then((c) => { load(); open(c.id); }, (e: unknown) => setError(describe(e)));
  const addProject = () => {
    const name = newProject.trim();
    if (!name) return;
    api.post("projects", { name }).then(() => { setNewProject(""); load(); }, (e: unknown) => setError(describe(e)));
  };
  const removeProject = (pid: string) => {
    if (!window.confirm("Delete this project? Its conversations are kept, outside any project.")) return;
    api.remove(`projects/${pid}`).then(() => { if (project === pid) setProject(""); load(); }, (e: unknown) => setError(describe(e)));
  };

  if (error && listing === null) return <p role="alert">{error}</p>;
  if (listing === null) return <p>Loading…</p>;
  return (
    <div className="grid gap-4 lg:grid-cols-[14rem_minmax(0,1fr)]">
      <aside aria-label="Conversations" className={`space-y-3 lg:sticky lg:top-4 lg:max-h-[calc(100vh-2rem)] lg:self-start lg:overflow-y-auto ${chosen ? "hidden lg:block" : ""}`}>
        <button type="button" onClick={create} className="w-full rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500">New conversation</button>
        <label className="block">
          <span className="sr-only">Search conversations</span>
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search conversations"
            className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900" />
        </label>
        <label className="block text-sm">
          <span className="sr-only">Filter by project</span>
          <select aria-label="Filter by project" value={project} onChange={(e) => setProject(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900">
            <option value="">All conversations</option>
            {listing.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <ul className="space-y-1">
          {listing.conversations.length === 0 && <li className="text-sm text-slate-500">No conversation yet.</li>}
          {listing.conversations.map((c) => (
            <li key={c.id}>
              <a href={`#/chat/${c.id}`} onClick={() => setChosen(c.id)} aria-current={chosen === c.id ? "page" : undefined}
                className={`block truncate rounded-xl px-3 py-2 text-sm ${chosen === c.id ? "bg-indigo-50 font-semibold dark:bg-indigo-950" : "hover:bg-slate-100 dark:hover:bg-slate-900"}`}>
                {c.title}
              </a>
            </li>
          ))}
        </ul>
        <details className="rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-800">
          <summary className="cursor-pointer font-medium">Projects</summary>
          <ul className="mt-2 space-y-1">
            {listing.projects.map((p) => (
              <li key={p.id} className="flex items-center justify-between gap-2">
                <span className="truncate">{p.name}</span>
                <button type="button" onClick={() => removeProject(p.id)} className="text-xs text-rose-700 underline dark:text-rose-300">Delete</button>
              </li>
            ))}
          </ul>
          <div className="mt-2 flex gap-2">
            <input aria-label="New project name" value={newProject} maxLength={80} onChange={(e) => setNewProject(e.target.value)} placeholder="New project"
              className="min-w-0 flex-1 rounded-lg border border-slate-300 px-2 py-1 dark:border-slate-700 dark:bg-slate-900" />
            <button type="button" onClick={addProject} className={buttonStyle}>Add</button>
          </div>
        </details>
        <p className="text-xs text-slate-500 dark:text-slate-400">Kept on this Spark; deleted after {listing.retention_days} days without use.</p>
      </aside>
      <section className={chosen ? "" : "hidden lg:block"}>
        {chosen ? (
          <>
            <button type="button" onClick={() => open(null)} className={`${buttonStyle} mb-3 lg:hidden`}>← Conversations</button>
            <Conversation key={chosen} id={chosen} modes={listing.modes} preference={preference} projects={listing.projects} voice={voice} tools={tools}
              onChanged={load} onDeleted={() => { open(null); load(); }} />
          </>
        ) : (
          <p className="text-sm text-slate-600 dark:text-slate-300">Choose a conversation or start a new one.</p>
        )}
      </section>
    </div>
  );
}
