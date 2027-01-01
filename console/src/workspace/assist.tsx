// Tools in the chat (ADR-0060): the menu of every tool the person may use, the card that waits for
// their click before anything changes, a tool's result, and the Execution panel beside the chat.
// What is shown comes from the Spark's own answers; nothing here decides who may do what.

import { useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { ApiError, api, describe, tool, type ChatMessage, type Proposal, type Tool } from "./api";
import { Structured } from "./data";
import { ToolForm } from "./form";
import { Icon } from "./icons";
import { Markdown } from "./markdown";
import { Preview, kindOf } from "./preview";
import { button } from "./tools";

export const nameOf = (name: string): string => { const w = name.replaceAll("_", " "); return w.charAt(0).toUpperCase() + w.slice(1); };

const link = "text-indigo-700 underline dark:text-indigo-300";
const RECEIPT = /^rcpt-[0-9a-f]{32}$/;

/** Every signed receipt named anywhere in a result. */
export function receiptsIn(value: unknown, found: string[] = []): string[] {
  if (typeof value === "string") { if (RECEIPT.test(value) && !found.includes(value)) found.push(value); }
  else if (Array.isArray(value)) value.forEach((v) => receiptsIn(v, found));
  else if (typeof value === "object" && value !== null) Object.values(value).forEach((v) => receiptsIn(v, found));
  return found;
}

type Source = { n: number; document_id: string; chunk: number; excerpt: string | null };

export function sourcesIn(result: unknown): Source[] {
  const r = (typeof result === "object" && result !== null ? result : {}) as Record<string, unknown>;
  const rows = [r.sources, r.results].find((v) => Array.isArray(v) && v.some((x) => typeof x === "object" && x !== null && "document_id" in x));
  return ((rows ?? []) as Record<string, unknown>[]).filter((x) => typeof x.document_id === "string").map((x, i) => ({
    n: typeof x.n === "number" ? x.n : i + 1, document_id: String(x.document_id), chunk: Number(x.chunk ?? 0), excerpt: typeof x.excerpt === "string" ? x.excerpt : null,
  }));
}

// --- a tool's result ------------------------------------------------------------------------

const PROSE = ["answer", "text", "caption", "description", "summary"];
const HIDDEN = new Set([...PROSE, "release", "sources", "citations", "status"]);

export function ToolView({ name, result, about }: { name: string; result: Record<string, unknown>; about?: string | undefined }) {
  const inner = (typeof result.result === "object" && result.result !== null ? result.result : result) as Record<string, unknown>;
  const prose = PROSE.filter((k) => typeof inner[k] === "string" && inner[k]);
  const rest = Object.fromEntries(Object.entries(inner).filter(([k, v]) => !HIDDEN.has(k) && v !== null && !(Array.isArray(v) && v.length === 0 && prose.length > 0)));
  const sources = sourcesIn(inner);
  const made = typeof inner.artifact_id === "string" && /^(generate|process|export)/.test(name) ? inner.artifact_id : null;
  const kind = made ? kindOf(name, inner) : null;
  const empty = Object.values(rest).every((v) => Array.isArray(v) && v.length === 0) && prose.length === 0;
  return (
    <div className="space-y-3">
      {prose.map((k) => <Markdown key={k} text={String(inner[k])} />)}
      {inner.answer === null && <p className="text-sm">Your documents do not answer this, or the answer could not be traced to them.</p>}
      {made && kind && <Preview key={made} id={made} kind={kind} about={about} />}
      {made && !kind && (
        <p className="flex items-center gap-2 rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700"><Icon name="file" /><a href="../viewer/" className={link}>Open or download the file in the managed viewer</a></p>
      )}
      {typeof inner.viewer_path === "string" && <p className="text-sm"><a href="../viewer/#vision" className={link}>Open the camera in the managed viewer</a></p>}
      {empty ? <p className="text-sm text-slate-600 dark:text-slate-300">Done. There is nothing to list.</p>
        : Object.keys(rest).length > 0 && (prose.length > 0 || kind
          ? <details><summary className="cursor-pointer text-xs text-slate-500 dark:text-slate-400">Details</summary><div className="mt-2"><Structured value={rest} /></div></details>
          : <Fields value={rest} />)}
      {sources.length > 0 && (
        <ol aria-label="Sources" className="space-y-1 text-xs text-slate-600 dark:text-slate-300">
          {sources.slice(0, 6).map((s, i) => <li key={i}><strong>[{s.n}]</strong> {s.excerpt ?? "not shown"} <span className="text-slate-500">(document …{s.document_id.slice(-4)}, part {s.chunk + 1})</span></li>)}
        </ol>
      )}
    </div>
  );
}

/** Short values side by side, lists and tables each under their own name; long ones scroll. */
function Fields({ value }: { value: Record<string, unknown> }) {
  const big = (v: unknown) => typeof v === "object" && v !== null && !(Array.isArray(v) && v.length === 0);
  const small = Object.entries(value).filter(([, v]) => !big(v));
  return (
    <div tabIndex={0} role="group" aria-label="Result" className="max-h-96 space-y-3 overflow-y-auto text-sm">
      {small.length > 0 && <Structured value={Object.fromEntries(small)} />}
      {Object.entries(value).filter(([, v]) => big(v)).map(([k, v]) => (
        <section key={k}><h3 className="mb-1 text-xs font-semibold text-slate-500 dark:text-slate-400">{k.replaceAll("_", " ")}</h3><Structured value={v} depth={1} /></section>
      ))}
    </div>
  );
}

/** The inputs of a run, in one line of plain words. */
export function inputsOf(args: Record<string, unknown> | undefined): string {
  const flat = (value: Record<string, unknown>): string[] => Object.entries(value).flatMap(([k, v]) => {
    if (typeof v === "object" && v !== null && !Array.isArray(v)) return flat(v as Record<string, unknown>);
    const said = Array.isArray(v) ? v.map(tidy).join(", ") : tidy(v);
    return [`${k.replace(/_ids?$/, "").replaceAll("_", " ")}: ${said.length > 90 ? `${said.slice(0, 90)}…` : said}`];
  });
  return flat(args ?? {}).join(" · ");
}
const tidy = (v: unknown): string => String(v).replace(/^((?:art|doc|col|job|sch)-)[0-9a-f]{28}([0-9a-f]{4})$/, "…$2");

// --- what waits for the person ----------------------------------------------------------------

export function ProposalCard({ proposal, tools, onRun }: {
  proposal: Proposal; tools: Map<string, Tool>; onRun: (name: string, args: Record<string, unknown>) => Promise<void>;
}) {
  const about = tools.get(proposal.tool);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!about) return <p className="text-sm">This needs a tool you may not use.</p>;
  const changes = about.kind === "write" && !about.runs_directly;
  const run = (args: Record<string, unknown>) => {
    setBusy(true); setError(null);
    onRun(about.name, args).catch((e: unknown) => setError(explain(e))).finally(() => setBusy(false));
  };
  return (
    <div role="group" aria-label={`Confirm ${nameOf(about.name)}`} className="space-y-3">
      <div>
        <p className="text-sm font-semibold">{changes ? "Check this before it runs" : "A little more is needed"}</p>
        <p className="text-sm text-slate-600 dark:text-slate-300">
          <strong>{nameOf(about.name)}</strong>: {about.description}
        </p>
        {about.destructive && <p className="mt-1 text-sm text-rose-800 dark:text-rose-200">This can delete something. It cannot be undone.</p>}
      </div>
      <ToolForm about={about} initial={proposal.arguments} action="Run" busy={busy} onRun={run} />
      {error && <p role="alert" className="text-sm text-rose-800 dark:text-rose-200">{error}</p>}
      <p className="text-xs text-slate-500">Nothing has run yet.</p>
    </div>
  );
}

export function explain(e: unknown): string {
  if (e instanceof ApiError && e.code === "invalid_schema") return "These inputs do not fit the tool. Check them and try again.";
  if (e instanceof ApiError && e.code === "quota_exceeded") return "A limit is reached. Try again later, or remove something first.";
  if (e instanceof ApiError && e.code === "approval_required") return `${describe(e)} After it is approved, press Run again.`;
  return describe(e);
}

// --- the menu of every tool --------------------------------------------------------------------

export function ToolMenu({ tools, onRun, onAttach, onClose }: {
  tools: Tool[]; onRun: (about: Tool, args: Record<string, unknown>) => Promise<void>; onAttach: () => void; onClose: () => void;
}) {
  const [query, setQuery] = useState("");
  const [chosen, setChosen] = useState<Tool | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const search = useRef<HTMLInputElement | null>(null);
  useEffect(() => search.current?.focus(), []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  const shown = useMemo(() => {
    const wanted = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return tools.filter((t) => { const all = `${t.name.replaceAll("_", " ")} ${t.name} ${t.group} ${t.description}`.toLowerCase(); return wanted.every((w) => all.includes(w)); });
  }, [tools, query]);
  const groups = [...new Set(shown.map((t) => t.group))];
  const pick = (t: Tool) => {
    if (t.name === "store_artifact") { onAttach(); onClose(); return; }
    setError(null); setChosen(t);
  };
  const run = (args: Record<string, unknown>) => {
    if (!chosen) return;
    setBusy(true); setError(null);
    onRun(chosen, args).then(onClose, (e: unknown) => setError(explain(e))).finally(() => setBusy(false));
  };
  return (
    <div role="dialog" aria-label="Use a tool" className="mb-2 flex max-h-[60vh] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-900">
      <div className="flex items-center gap-2 border-b border-slate-200 p-3 dark:border-slate-800">
        {chosen ? (
          <button type="button" className={button} onClick={() => setChosen(null)}>← All tools</button>
        ) : (
          <label className="flex min-w-0 flex-1 items-center gap-2 text-slate-500"><Icon name="search" />
            <input ref={search} type="search" aria-label="Find a tool" value={query} onChange={(e) => setQuery(e.target.value)} placeholder={`Search your ${tools.length} tools`}
              className="w-full bg-transparent text-sm text-slate-900 outline-none dark:text-slate-100" />
          </label>
        )}
        {chosen && <strong className="min-w-0 flex-1 truncate text-sm">{nameOf(chosen.name)}</strong>}
        <button type="button" aria-label="Close the tools" className="rounded-lg p-1 hover:bg-slate-100 dark:hover:bg-slate-800" onClick={onClose}><Icon name="close" /></button>
      </div>
      <div className="overflow-y-auto p-3">
        {chosen ? (
          <div className="space-y-3">
            <p className="text-sm text-slate-600 dark:text-slate-300">{chosen.description}</p>
            {!chosen.from_chat ? <p className="text-sm">Use Start voice under the message box for this.</p>
              : <ToolForm key={chosen.name} about={chosen} action="Run" busy={busy} onRun={run} />}
            {chosen.destructive && <p className="text-sm text-rose-800 dark:text-rose-200">This can delete something. It cannot be undone.</p>}
            {error && <p role="alert" className="text-sm text-rose-800 dark:text-rose-200">{error}</p>}
          </div>
        ) : groups.length === 0 ? <p className="text-sm">No tool matches.</p> : groups.map((g) => (
          <section key={g} className="mb-3">
            <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">{g}</h3>
            <ul className="grid gap-1 sm:grid-cols-2">
              {shown.filter((t) => t.group === g).map((t) => (
                <li key={t.name}>
                  <button type="button" onClick={() => pick(t)} className="w-full rounded-xl px-3 py-2 text-left hover:bg-slate-100 dark:hover:bg-slate-800">
                    <span className="block text-sm font-medium">{nameOf(t.name)}</span>
                    <span className="block truncate text-xs text-slate-500 dark:text-slate-400">{t.description}</span>
                  </button>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}

// --- the Execution panel ------------------------------------------------------------------------

type Checked = {
  permitted: boolean; side_effect: string | null; reaches_outside: boolean | null; runs_as_job: boolean | null; approval: string | null;
  release_formats: string[]; disclosure: { fields: string[]; result_fields: string[]; output_label: string; destinations: string[]; ledger_recorded: boolean } | null;
};

function Row({ icon, head, children, tone = "plain" }: { icon: string; head: string; children?: ReactNode; tone?: "plain" | "good" | "bad" }) {
  const tones = { plain: "", good: "bg-indigo-50 dark:bg-indigo-950/60", bad: "bg-rose-50 dark:bg-rose-950/60" };
  return (
    <div className={`flex gap-3 rounded-xl border border-slate-200 p-3 dark:border-slate-700 ${tones[tone]}`}>
      <Icon name={icon} className={`h-5 w-5 ${tone === "bad" ? "text-rose-700 dark:text-rose-300" : "text-indigo-600 dark:text-indigo-300"}`} />
      <div className="min-w-0 text-sm"><p className="font-semibold">{head}</p><div className="break-words text-xs text-slate-600 dark:text-slate-300">{children}</div></div>
    </div>
  );
}

const STATES: Record<string, string> = { succeeded: "Finished", failed: "Failed", canceled: "Canceled", timed_out: "Ran out of time", unavailable: "No longer available", not_kept: "Finished; shown once, not stored" };

export function Execution({ answer, renderReceipt, onClose }: { answer: ChatMessage | null; renderReceipt: (id: string) => ReactNode; onClose: () => void }) {
  const [tab, setTab] = useState<"Run" | "Sources" | "Receipt">("Run");
  const [checked, setChecked] = useState<Checked | null>(null);
  const name = answer?.step === "choice" ? undefined : answer?.tool;
  useEffect(() => {
    setChecked(null);
    if (!name) return;
    let on = true;
    tool<Checked>("preview_execution", { tool: name }, { background: true }).then((c) => { if (on) setChecked(c); }, () => undefined);
    return () => { on = false; };
  }, [name]);
  const sources = sourcesIn(answer?.result);
  const receipts = receiptsIn(answer?.result);
  const result = answer?.result as { steps?: { capability?: string; tool?: string; outcome: string }[] } | undefined;
  const steps = Array.isArray(result?.steps) ? result.steps : [];
  return (
    <aside aria-label="Execution" className="flex max-h-[calc(100vh-6rem)] flex-col rounded-2xl border border-slate-200 bg-white xl:sticky xl:top-4 dark:border-slate-800 dark:bg-slate-900">
      <div className="flex items-center justify-between px-4 pt-4"><h2 className="text-lg font-bold">Execution</h2>
        <button type="button" aria-label="Close the Execution panel" onClick={onClose} className="rounded-lg p-1 hover:bg-slate-100 dark:hover:bg-slate-800"><Icon name="close" /></button></div>
      <div role="tablist" aria-label="Execution details" className="flex border-b border-slate-200 px-2 dark:border-slate-800">
        {(["Run", "Sources", "Receipt"] as const).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
            className={`flex-1 border-b-2 px-2 py-2 text-sm ${tab === t ? "border-indigo-600 font-semibold text-indigo-700 dark:text-indigo-300" : "border-transparent text-slate-600 dark:text-slate-300"}`}>{t}</button>
        ))}
      </div>
      <div role="tabpanel" aria-label={tab} className="space-y-3 overflow-y-auto p-4">
        {!answer ? <p className="text-sm text-slate-600 dark:text-slate-300">What ran for an answer appears here.</p>
          : tab === "Run" ? (
            <>
              <h3 className="text-sm font-bold">Tool decisions</h3>
              {answer.step !== undefined && answer.step !== "choice" && <Row icon="check" head="Choice">{answer.arguments && Object.keys(answer.arguments).length > 0 ? "Inputs filled in and checked against the tool" : "Tool chosen"}</Row>}
              {name ? <Row icon={answer.state === "failed" || answer.state === "timed_out" ? "close" : "check"} tone={answer.state === "failed" ? "bad" : "plain"} head={nameOf(name)}>{STATES[answer.state ?? ""] ?? "Working"}{answer.arguments && inputsOf(answer.arguments) ? <span className="block">{inputsOf(answer.arguments)}</span> : null}</Row>
                : <Row icon="tools" head="Choosing a tool">{answer.proposal ? "Waiting for you" : "Working"}</Row>}
              {steps.map((s, i) => <Row key={i} icon={s.outcome === "succeeded" ? "check" : "close"} head={nameOf(s.capability ?? s.tool ?? "step")}>{s.outcome.toLowerCase().replaceAll("_", " ")}</Row>)}
              {checked && (
                <>
                  <h3 className="pt-1 text-sm font-bold">Permissions</h3>
                  <Row icon={checked.permitted ? "check" : "close"} tone={checked.permitted ? "good" : "bad"} head={checked.permitted ? "Allowed" : "Not allowed now"}>
                    {checked.side_effect === "none" ? "Only reads" : "Changes or creates something"}{checked.approval && checked.approval !== "not_needed" ? "; needs the owner's approval" : ""}{checked.reaches_outside ? "; reaches outside this Spark" : "; stays on this Spark"}
                  </Row>
                  <h3 className="pt-1 text-sm font-bold">Disclosure</h3>
                  <Row icon="shield" head={checked.release_formats.length > 0 ? checked.release_formats.map(nameOf).join(", ") : "As declared"}>
                    {checked.disclosure?.result_fields.length ? `Only these fields are shown to you: ${checked.disclosure.result_fields.map((f) => f.replaceAll("_", " ")).join(", ")}` : "Only the tool's approved result is shown to you"}
                    {checked.disclosure?.ledger_recorded ? ". Each release is counted in the ledger." : ""}
                  </Row>
                </>
              )}
            </>
          ) : tab === "Sources" ? (
            sources.length === 0 ? <p className="text-sm text-slate-600 dark:text-slate-300">This answer names no document.</p>
              : sources.map((s, i) => <Row key={i} icon="file" head={`[${s.n}] Document …${s.document_id.slice(-4)}, part ${s.chunk + 1}`}>{s.excerpt ?? "not shown"}</Row>)
          ) : receipts.length === 0 ? <p className="text-sm text-slate-600 dark:text-slate-300">This answer carries no signed receipt. Releases of private figures and workflow or agent steps have one.</p>
            : receipts.slice(0, 12).map((id) => <Row key={id} icon="file" head="Signed execution receipt">{renderReceipt(id)}</Row>)}
      </div>
    </aside>
  );
}

export type Verified = { valid: boolean; problem: string | null; capability: string | null; issued_at: string };
export const verifyReceipt = (id: string) => api.post<Verified>(`receipts/${id}/verify`, {});
