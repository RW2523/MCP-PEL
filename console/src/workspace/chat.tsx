// Conversations (W2, ADR-0036). A person writes in plain words; the workspace API turns each
// message into one gateway call (ask, or generate_text with the conversation as context) and shows
// only what the gateway released for it, fetched again each time. Nothing here decides who may do
// what, and nothing is kept in the browser beyond this page's memory.

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { api, describe, type ChatMessage, type ConversationSummary, type Mode, type Project } from "./api";
import { Markdown } from "./markdown";
import { follow } from "./tools";
import { Talk, type VoiceTools } from "./voice";

const RUNNING = new Set(["queued", "running", "retry_wait", "cancel_requested"]);
const LIMITS: Record<Mode, number> = { auto: 2000, text: 8000 };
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

// --- structured results -------------------------------------------------------------------

export function Structured({ value, depth = 0 }: { value: unknown; depth?: number }): ReactNode {
  if (value === null || value === undefined) return <span className="text-slate-500">—</span>;
  if (typeof value === "string") return value.length > 160 ? <Markdown text={value} /> : <span>{value}</span>;
  if (typeof value === "number") return <span className="tabular-nums">{value.toLocaleString()}</span>;
  if (typeof value === "boolean") return <span>{value ? "yes" : "no"}</span>;
  if (depth > 3) return <code className="text-xs">{JSON.stringify(value).slice(0, 200)}</code>;
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-slate-500">none</span>;
    const rows = value.filter((v): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v));
    if (rows.length === value.length) {
      const columns = [...new Set(rows.flatMap((r) => Object.keys(r)))].slice(0, 8);
      return (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead><tr>{columns.map((c) => <th key={c} className="border-b border-slate-200 px-2 py-1 font-semibold dark:border-slate-700">{c.replaceAll("_", " ")}</th>)}</tr></thead>
            <tbody>
              {rows.slice(0, 50).map((r, i) => (
                <tr key={i} className="border-b border-slate-100 align-top dark:border-slate-800">
                  {columns.map((c) => <td key={c} className="px-2 py-1"><Structured value={r[c]} depth={depth + 1} /></td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    return <ul className="list-disc pl-5">{value.slice(0, 50).map((v, i) => <li key={i}><Structured value={v} depth={depth + 1} /></li>)}</ul>;
  }
  const entries = Object.entries(value as Record<string, unknown>);
  return (
    <dl className="grid grid-cols-[minmax(6rem,auto)_1fr] gap-x-3 gap-y-1 text-xs">
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-slate-500 dark:text-slate-400">{k.replaceAll("_", " ")}</dt>
          <dd className="min-w-0 break-words"><Structured value={v} depth={depth + 1} /></dd>
        </div>
      ))}
    </dl>
  );
}

type Verified = { valid: boolean; problem: string | null; capability: string | null; issued_at: string };

function Receipt({ id }: { id: string }) {
  const [checked, setChecked] = useState<Verified | null>(null);
  const [error, setError] = useState<string | null>(null);
  const verify = () => api.post<Verified>(`receipts/${id}/verify`, {}).then(setChecked, (e: unknown) => setError(describe(e)));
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
      {file && <p><a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">Open the file in the managed viewer</a></p>}
      {result !== null && <Structured value={result} />}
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

function Answer({ message, onCancel, onRetry }: { message: ChatMessage; onCancel: () => void; onRetry: () => void }) {
  const state = message.state ?? "queued";
  const running = RUNNING.has(state);
  const started = useMemo(() => Date.parse(message.created_at), [message.created_at]);
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [running]);
  const result = message.result as Record<string, unknown> | undefined;
  return (
    <article aria-label="Answer" data-message className="rounded-2xl border border-slate-200 bg-white p-3 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      {running && (
        <p role="status" className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
          <span className="animate-spin inline-block h-3 w-3 rounded-full border-2 border-indigo-500 border-t-transparent" aria-hidden="true" />
          {STATE_WORDS[message.waiting_for ?? state] ?? state}… {Math.max(0, Math.floor((now - started) / 1000))} s
          {state !== "cancel_requested" && <button type="button" onClick={onCancel} className={buttonStyle}>Stop</button>}
        </p>
      )}
      {state === "succeeded" && result && ("text" in result ? <TextView result={result as unknown as TextResult} /> : <AskView result={result as unknown as AskResult} />)}
      {state === "unavailable" && (
        <p className="text-sm text-slate-600 dark:text-slate-300">This answer is no longer available under your current access (for example, your grant ended).</p>
      )}
      {!running && state !== "succeeded" && state !== "unavailable" && (
        <p className="text-sm text-slate-600 dark:text-slate-300">{STATE_WORDS[state] ?? state}{message.error_code ? ` (${message.error_code.replaceAll("_", " ")})` : ""}.</p>
      )}
      {!running && (
        <div className="mt-2 flex gap-2">
          <button type="button" onClick={onRetry} className={buttonStyle}>{state === "succeeded" ? "Ask again" : "Retry"}</button>
        </div>
      )}
    </article>
  );
}

/** What a finished answer says aloud: only text the page already shows for it. */
function wordsOf(m: ChatMessage): string {
  if (m.state !== "succeeded") return m.state === "canceled" ? "" : "That did not work. The details are on the screen.";
  const result = m.result as Partial<AskResult & TextResult> | undefined;
  if (typeof result?.text === "string") return result.text;
  if (typeof result?.answer === "string") return result.answer;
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

function Conversation({ id, modes, preference, projects, voice, onChanged, onDeleted }: {
  id: string; voice: VoiceTools | null; modes: Mode[]; preference: "quality" | "speed"; projects: Project[];
  onChanged: () => void; onDeleted: () => void;
}) {
  const [shown, setShown] = useState<Shown | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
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
  useEffect(() => {
    // a block body on purpose: newer browsers return a Promise from scroll methods, and an
    // effect must return nothing or a cleanup function
    void end.current?.scrollIntoView?.({ block: "end" });
  }, [shown?.messages.at(-1)?.id]);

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

  // Progress: only unfinished answers are asked about again, every two seconds.
  const pending = (shown?.messages ?? []).filter((m) => m.role === "assistant" && RUNNING.has(m.state ?? "queued")).map((m) => m.id);
  const pendingKey = pending.join(",");
  useEffect(() => {
    if (!pendingKey) return;
    const timer = window.setInterval(() => {
      for (const mid of pendingKey.split(",")) {
        api.get<ChatMessage>(`answers/${mid}`, { background: true }).then(
          (fresh) => setShown((s) => (s ? { ...s, messages: s.messages.map((m) => (m.id === mid ? fresh : m)) } : s)),
          () => undefined,
        );
      }
    }, 2000);
    return () => window.clearInterval(timer);
  }, [pendingKey]);

  // W6: a send whose reply was lost (a dropped connection) is sent again with the same key, so
  // the server answers with the message it already has instead of starting a second job.
  const attempt = useRef<{ key: string; sent: string } | null>(null);
  const [aloud, setAloud] = useState<string | null>(null); // the answer to speak when it is ready
  const send = (words?: string) => {
    const body = (words ?? draft).trim();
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
        if (words === undefined) setDraft("");
        else setAloud(sent.answer.id);
        setShown((s) => (s ? { ...s, messages: [...s.messages.filter((m) => m.id !== sent.message.id), sent.message, sent.answer] } : s));
        onChanged();
      },
      (e: unknown) => { setError(describe(e)); if (words !== undefined) setDraft((d) => (d ? d : words)); },
    ).finally(() => setSending(false));
  };
  // Spoken words become an ordinary message (ADR-0050): the same request a typed one makes.
  const latestSend = useRef(send);
  latestSend.current = send;
  const heard = useCallback((words: string, now: boolean) => {
    if (now) latestSend.current(words.slice(0, 2000));
    else setDraft((d) => (d ? `${d} ${words}` : words).slice(0, 2000));
  }, []);
  const answered = shown?.messages.find((m) => m.id === aloud && !RUNNING.has(m.state ?? "queued"));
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
      (r) => setShown((s) => (s ? { ...s, messages: [...s.messages, r.answer] } : s)),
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
  return (
    <div className="flex min-h-[60vh] flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        {renaming === null ? (
          <h2 className="text-base font-semibold">{shown.title}</h2>
        ) : (
          <input aria-label="Conversation title" value={renaming} maxLength={120} onChange={(e) => setRenaming(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && rename()} className="rounded-lg border border-slate-300 px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900" />
        )}
        {renaming === null ? (
          <button type="button" className={buttonStyle} onClick={() => setRenaming(shown.title)}>Rename</button>
        ) : (
          <button type="button" className={buttonStyle} onClick={rename}>Save title</button>
        )}
        <label className="text-sm">
          <span className="sr-only">Project</span>
          <select aria-label="Project" value={shown.project_id ?? ""} onChange={(e) => fetchPatch(e.target.value ? { project_id: e.target.value } : { clear_project: true })}
            className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900">
            <option value="">No project</option>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <button type="button" className={`${buttonStyle} text-rose-800 dark:text-rose-200`} onClick={remove}>Delete</button>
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
          <p className="text-sm text-slate-600 dark:text-slate-300">Describe what you need in plain words. MCP-PEL chooses the tools you may use, runs them on this Spark and shows only what is released to you.</p>
        )}
        {shown.messages.map((m) =>
          m.role === "user" ? (
            <div key={m.id} data-message className="ml-auto max-w-[85%] rounded-2xl bg-indigo-600 px-3 py-2 text-sm text-white whitespace-pre-wrap">
              {m.body}
              <span className="mt-1 block text-right text-[10px] opacity-75">{m.mode === "auto" ? "auto" : "text model"}</span>
            </div>
          ) : (
            <Answer key={m.id} message={m} onCancel={() => cancel(m.id)} onRetry={() => retry(m.id)} />
          ),
        )}
        <div ref={end} />
      </div>
      <div className="sticky bottom-20 rounded-2xl border border-slate-200 bg-white p-3 shadow md:bottom-2 dark:border-slate-800 dark:bg-slate-900">
        <label className="block">
          <span className="sr-only">Message</span>
          <textarea value={draft} maxLength={limit} rows={3} placeholder="Ask anything you are allowed to…"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) send(); }}
            className="w-full resize-y rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-950" />
        </label>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {modes.length > 1 && (
            <label className="text-sm">
              <span className="sr-only">How to answer</span>
              <select aria-label="How to answer" value={mode} onChange={(e) => setMode(e.target.value as Mode)}
                className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900">
                <option value="auto">Auto: MCP-PEL picks the tools</option>
                <option value="text">Text model with this conversation</option>
              </select>
            </label>
          )}
          {mode === "text" && (
            <label className="text-sm">
              <span className="sr-only">Model</span>
              <select aria-label="Model" value={speed} onChange={(e) => setSpeed(e.target.value as "quality" | "speed")}
                className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900">
                <option value="quality">Best quality (Qwen4)</option>
                <option value="speed">Fastest measured backend</option>
              </select>
            </label>
          )}
          <span className="text-xs text-slate-500">{draft.length}/{limit}</span>
          <span className="flex-1" />
          <button type="button" onClick={showPreview} className={buttonStyle}>Preview</button>
          <button type="button" onClick={() => send()} disabled={sending || !draft.trim()}
            className="rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50">
            {sending ? "Sending…" : "Send"}
          </button>
        </div>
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
  );
}

// --- the section --------------------------------------------------------------------------

type Listing = { conversations: ConversationSummary[]; projects: Project[]; modes: Mode[]; memory_allowed: boolean; retention_days: number };

function chosenFromHash(): string | null {
  const m = /^#\/chat\/([0-9a-f-]{36})$/.exec(window.location.hash);
  return m?.[1] ?? null;
}

export function Chat({ preference, voice }: { preference: "quality" | "speed"; voice: VoiceTools | null }) {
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
    <div className="grid gap-4 lg:grid-cols-[18rem_1fr]">
      <aside aria-label="Conversations" className={`space-y-3 ${chosen ? "hidden lg:block" : ""}`}>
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
            <Conversation key={chosen} id={chosen} modes={listing.modes} preference={preference} projects={listing.projects} voice={voice}
              onChanged={load} onDeleted={() => { open(null); load(); }} />
          </>
        ) : (
          <p className="text-sm text-slate-600 dark:text-slate-300">Choose a conversation or start a new one.</p>
        )}
      </section>
    </div>
  );
}
