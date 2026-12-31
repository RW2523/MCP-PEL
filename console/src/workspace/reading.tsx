// Collections (ADR-0054) and cited summaries and comparisons (ADR-0056). A collection is a
// person's own list of documents: it gives nobody access to anything, and the Spark checks every
// document again each time it is read.

import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";

import { describe, tool } from "./api";
import { button, field, primary, runJob, shared, stateWord } from "./tools";

export type Group = { collection_id: string; name: string; document_ids: string[]; unavailable: number };
export type Doc = { document_id: string; label: string; owned: boolean; chunks: number };
export type Retrieval = { strategy: string; used: string[]; reason: string };
type Source = { n: number; document_id: string; chunk: number; excerpt: string };
type Read = { document_id: string; label: string; passages_read: number; passages_total: number };
type Summary = { documents: (Read & { points: { text: string; citations: number[] }[]; dropped: number })[]; documents_left_out: number; sources: Source[] };
type Comparison = {
  documents: Read[]; documents_left_out: number; dropped: number; sources: Source[];
  points: { topic: string; relation: "same" | "different" | "one_only"; statements: { document_id: string; text: string; citations: number[] }[] }[];
};

export const short = (id: string) => `${id.slice(0, 8)}…${id.slice(-4)}`;

export const STRATEGIES: [string, string][] = [
  ["auto", "Choose the way of searching for me"],
  ["keyword", "By words"],
  ["vector", "By meaning"],
  ["graph", "By the knowledge graph"],
  ["hybrid", "All of them together"],
];
const WAYS: Record<string, string> = { keyword: "words", vector: "meaning", graph: "the knowledge graph" };
const REASONS: Record<string, string> = {
  asked_for: "you asked for it", exact_words: "the question contains exact words or codes",
  names_in_graph: "the question names things in your knowledge graphs", general: "a general question",
  model_unavailable: "the model for searching by meaning cannot run now", nothing_found: "the first way found nothing",
};

/** How the passages were found and why (ADR-0055). */
export function Found({ how }: { how: Retrieval | undefined }) {
  if (!how) return null;
  const used = how.used.map((u) => WAYS[u] ?? u).join(" and ");
  return <p className="text-xs text-slate-500">Searched by {used || "words"}: {REASONS[how.reason] ?? how.reason}.</p>;
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Picker({ documents, chosen, onChange, legend }: { documents: Doc[]; chosen: string[]; onChange: (ids: string[]) => void; legend: string }) {
  return (
    <fieldset className="max-h-48 overflow-y-auto rounded-xl border border-slate-200 p-2 text-sm dark:border-slate-700">
      <legend className="px-1 text-xs text-slate-500">{legend}</legend>
      {documents.length === 0 && <p className="text-slate-500">No searchable document yet.</p>}
      {documents.map((d) => (
        <label key={d.document_id} className="flex items-center gap-2 py-0.5">
          <input type="checkbox" checked={chosen.includes(d.document_id)}
            onChange={(e) => onChange(e.target.checked ? [...chosen, d.document_id] : chosen.filter((x) => x !== d.document_id))} />
          <code>{short(d.document_id)}</code> <span className="text-xs text-slate-500">{d.chunks} parts · {d.label}{d.owned ? "" : " · shared with you"}</span>
        </label>
      ))}
    </fieldset>
  );
}

/** The person's documents and collections, asked for again whenever ``version`` changes. */
function useLibrary(version: number, collections: boolean) {
  const [documents, setDocuments] = useState<Doc[]>([]);
  const [groups, setGroups] = useState<Group[]>([]);
  const load = useCallback(() => {
    shared<{ documents: Doc[] }>("list_documents").then((r) => setDocuments(r.documents), () => undefined);
    if (collections) shared<{ collections: Group[] }>("list_collections").then((r) => setGroups(r.collections), () => undefined);
  }, [collections]);
  useEffect(load, [load, version]);
  return { documents, groups };
}

export function Collections({ version, onChanged }: { version: number; onChanged: () => void }) {
  const { documents, groups } = useLibrary(version, true);
  const [open, setOpen] = useState<string | null>(null); // a collection being changed, or "new"
  const [name, setName] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const edit = (g: Group | null) => {
    setMessage(null); setOpen(g ? g.collection_id : "new"); setName(g?.name ?? ""); setChosen(g?.document_ids ?? []);
  };
  const finished = (words: string) => () => { setOpen(null); setMessage(words); onChanged(); };
  const refused = (e: unknown) => setMessage(describe(e));
  const save = () => {
    const before = groups.find((g) => g.collection_id === open);
    if (!before) {
      tool("create_collection", { name: name.trim(), document_ids: chosen }).then(finished("Collection made."), refused);
      return;
    }
    const add = chosen.filter((d) => !before.document_ids.includes(d));
    const drop = before.document_ids.filter((d) => !chosen.includes(d));
    tool("update_collection", {
      collection_id: before.collection_id,
      ...(name.trim() !== before.name ? { name: name.trim() } : {}),
      ...(add.length ? { add_document_ids: add } : {}), ...(drop.length ? { remove_document_ids: drop } : {}),
    }).then(finished("Collection changed."), refused);
  };
  const remove = (g: Group) => {
    if (!window.confirm(`Delete the collection “${g.name}”? Its documents stay.`)) return;
    tool("delete_collection", { collection_id: g.collection_id }).then(finished("Collection deleted. Its documents are still here."), refused);
  };
  return (
    <Card title="Collections">
      <p className="mb-2 text-xs text-slate-500">Your own groups of documents, to search, summarise or compare together. Only you see them, and they share nothing.</p>
      {message && <p role="status" className="mb-2 text-sm">{message}</p>}
      <ul className="divide-y divide-slate-100 dark:divide-slate-800">
        {groups.map((g) => (
          <li key={g.collection_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
            <span className="min-w-0 break-words">{g.name} <span className="text-xs text-slate-500">{g.document_ids.length} documents{g.unavailable ? ` · ${g.unavailable} no longer available to you` : ""}</span></span>
            <span className="flex gap-2">
              <button type="button" className={button} onClick={() => edit(g)}>Change</button>
              <button type="button" className={`${button} text-rose-800 dark:text-rose-200`} onClick={() => remove(g)}>Delete</button>
            </span>
          </li>
        ))}
      </ul>
      {open === null ? <button type="button" className={`${button} mt-2`} onClick={() => edit(null)}>New collection</button> : (
        <div className="mt-2 space-y-2">
          <input aria-label="Collection name" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} placeholder="Name" className={`${field} w-full`} />
          <Picker documents={documents} chosen={chosen} onChange={setChosen} legend="Documents in it" />
          <div className="flex gap-2">
            <button type="button" className={primary} disabled={!name.trim()} onClick={save}>Save collection</button>
            <button type="button" className={button} onClick={() => setOpen(null)}>Cancel</button>
          </div>
        </div>
      )}
    </Card>
  );
}

function Cited({ text, citations }: { text: string; citations: number[] }) {
  return <>{text} <span className="text-xs text-slate-500">{citations.map((n) => `[${n}]`).join(" ")}</span></>;
}

function Sources({ sources }: { sources: Source[] }) {
  if (sources.length === 0) return null;
  return (
    <details className="text-xs">
      <summary className="cursor-pointer">The {sources.length} passages cited</summary>
      <ol className="mt-1 space-y-1">
        {sources.map((s) => <li key={s.n}>[{s.n}] “{s.excerpt}” <span className="text-slate-500">({short(s.document_id)}, part {s.chunk + 1})</span></li>)}
      </ol>
    </details>
  );
}

function coverage(d: Read): string {
  return d.passages_read < d.passages_total ? `only ${d.passages_read} of ${d.passages_total} parts read` : `all ${d.passages_total} parts read`;
}

/** Said whenever something is missing from what is shown. */
function LeftOut({ documents, dropped }: { documents: number; dropped: number }) {
  if (!documents && !dropped) return null;
  return (
    <p role="note" className="text-xs text-amber-800 dark:text-amber-200">
      {documents > 0 && `${documents} document(s) of the collection were left out. `}
      {dropped > 0 && `${dropped} point(s) were not supported by the passages they cited, and are not shown.`}
    </p>
  );
}

const RELATIONS = { same: "They agree", different: "They differ", one_only: "Only in one" };

export function Reading({ tools, version }: { tools: Set<string>; version: number }) {
  const { documents, groups } = useLibrary(version, tools.has("list_collections"));
  const ways = (["summarize_documents", "compare_documents"] as const).filter((n) => tools.has(n));
  const [what, setWhat] = useState<string>(ways[0] ?? "summarize_documents");
  const [group, setGroup] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [about, setAbout] = useState("");
  const [state, setState] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const comparing = what === "compare_documents";
  const known = chosen.filter((id) => documents.some((d) => d.document_id === id)); // one may be gone
  const enough = group !== "" || (comparing ? known.length >= 2 && known.length <= 4 : known.length >= 1 && known.length <= 8);
  const go = () => {
    setSummary(null); setComparison(null); setMessage(null); setState("queued");
    const args = { ...(group ? { collection_id: group } : { document_ids: known }), ...(about.trim() ? { about: about.trim() } : {}) };
    runJob<Summary | Comparison>(what, args, (s, id) => { setState(s); setJob(id); }).then(
      (r) => ("points" in r ? setComparison(r) : setSummary(r)), (e: unknown) => setMessage(describe(e)),
    ).finally(() => { setState(null); setJob(null); });
  };
  const stop = () => { if (job) tool("cancel_job", { job_id: job }).catch((e: unknown) => setMessage(describe(e))); };
  return (
    <Card title="Summarise or compare">
      <div className="grid gap-2 sm:grid-cols-2">
        <select aria-label="What to do" value={what} onChange={(e) => setWhat(e.target.value)} className={field}>
          {ways.map((w) => <option key={w} value={w}>{w === "summarize_documents" ? "Summarise (1 to 8 documents)" : "Compare (2 to 4 documents)"}</option>)}
        </select>
        <select aria-label="Which documents" value={group} onChange={(e) => setGroup(e.target.value)} className={field}>
          <option value="">Documents I choose below</option>
          {groups.map((g) => <option key={g.collection_id} value={g.collection_id}>Collection: {g.name}</option>)}
        </select>
        {group === "" && <div className="sm:col-span-2"><Picker documents={documents} chosen={known} onChange={setChosen} legend="Documents" /></div>}
        <input aria-label="About" value={about} maxLength={300} onChange={(e) => setAbout(e.target.value)} placeholder="Optional: only about…" className={`${field} sm:col-span-2`} />
      </div>
      <div className="mt-2 flex gap-2">
        <button type="button" className={primary} disabled={state !== null || !enough} onClick={go}>{state ? `${stateWord(state)}…` : comparing ? "Compare" : "Summarise"}</button>
        {state !== null && <button type="button" className={button} disabled={!job} onClick={stop}>Stop</button>}
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {summary && (
        <div aria-label="Summary" role="group" className="mt-3 space-y-3 text-sm">
          {summary.documents.map((d) => (
            <div key={d.document_id}>
              <p className="font-medium"><code>{short(d.document_id)}</code> <span className="text-xs font-normal text-slate-500">{coverage(d)}</span></p>
              {d.points.length === 0 ? <p>No point could be traced to this document, so none is shown.</p> : (
                <ul className="list-disc pl-5">{d.points.map((p, i) => <li key={i}><Cited {...p} /></li>)}</ul>
              )}
            </div>
          ))}
          <LeftOut documents={summary.documents_left_out} dropped={summary.documents.reduce((n, d) => n + d.dropped, 0)} />
          <Sources sources={summary.sources} />
        </div>
      )}
      {comparison && (
        <div aria-label="Comparison" role="group" className="mt-3 space-y-3 text-sm">
          <p className="text-xs text-slate-500">{comparison.documents.map((d) => `${short(d.document_id)}: ${coverage(d)}`).join(" · ")}. Whether two statements agree is the local model's reading: check the passages.</p>
          {comparison.points.length === 0 && <p>No point could be traced to the documents, so none is shown.</p>}
          {comparison.points.map((p, i) => (
            <div key={i} className="rounded-xl border border-slate-200 p-2 dark:border-slate-700">
              <p className="font-medium">{p.topic} <span className="text-xs font-normal text-slate-500">{RELATIONS[p.relation]}</span></p>
              <ul>{p.statements.map((s, j) => <li key={j}><code className="text-xs">{short(s.document_id)}</code> <Cited {...s} /></li>)}</ul>
            </div>
          ))}
          <LeftOut documents={comparison.documents_left_out} dropped={comparison.dropped} />
          <Sources sources={comparison.sources} />
        </div>
      )}
    </Card>
  );
}
