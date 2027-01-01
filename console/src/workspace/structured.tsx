// Structured output (ADR-0047): a text turned into JSON of a shape the person chose, shown as a
// form, a table or JSON. The Spark reads the shape and checks the answer against it; this page only
// helps to write one. Everything is shown as text, never as markup.

import { useState } from "react";

import { describe, tool } from "./api";
import { Structured } from "./data";
import { button, field, primary, runJob, stateWord } from "./tools";

type Kind = "string" | "integer" | "number" | "boolean" | "choice" | "list";
type Row = { id: number; name: string; kind: Kind; choices: string; required: boolean };
type Result = { valid: boolean; output_json: string | null; problems: string[]; attempts: number; model: string };
type View = "form" | "table" | "json";
type Shape = Record<string, unknown>;

const KINDS: [Kind, string][] = [
  ["string", "Text"], ["integer", "Whole number"], ["number", "Number"], ["boolean", "Yes or no"],
  ["choice", "One of a list"], ["list", "Several texts"],
];
const NAME = /^[A-Za-z][A-Za-z0-9_ -]{0,63}$/;

function shapeOf(row: Row): Shape {
  const orNothing = (t: string) => (row.required ? t : [t, "null"]);
  if (row.kind === "choice") {
    const options = [...new Set(row.choices.split(",").map((c) => c.trim()).filter(Boolean))];
    return { type: orNothing("string"), enum: row.required ? options : [...options, null] };
  }
  if (row.kind === "list") return { type: orNothing("array"), items: { type: "string" } };
  return { type: orNothing(row.kind) };
}

/** The JSON Schema for the chosen fields: one record, or a list of such records. */
export function schemaOf(rows: Row[], many: boolean): Shape {
  const record = {
    type: "object", properties: Object.fromEntries(rows.map((r) => [r.name.trim(), shapeOf(r)])),
    required: rows.map((r) => r.name.trim()),
  };
  return many ? { type: "object", properties: { records: { type: "array", items: record } }, required: ["records"] } : record;
}

const isRecord = (v: unknown): v is Shape => typeof v === "object" && v !== null && !Array.isArray(v);

/** The first list of records in the answer, or the answer itself as one row. */
function tableOf(value: unknown): Shape[] {
  if (isRecord(value)) {
    for (const v of Object.values(value)) if (Array.isArray(v) && v.length > 0 && v.every(isRecord)) return v;
    return [value];
  }
  return [];
}

function FormView({ value, path }: { value: unknown; path: string }) {
  if (isRecord(value)) {
    return (
      <div className="space-y-2">
        {Object.entries(value).map(([k, v]) => {
          const at = `${path}${k}`;
          if (isRecord(v) || (Array.isArray(v) && v.some(isRecord))) {
            return (
              <fieldset key={k} className="rounded-xl border border-slate-200 p-2 dark:border-slate-700">
                <legend className="px-1 text-xs">{k}</legend>
                <FormView value={v} path={`${at}.`} />
              </fieldset>
            );
          }
          const shown = v === null ? "" : Array.isArray(v) ? v.map(String).join("\n") : typeof v === "boolean" ? (v ? "yes" : "no") : String(v);
          return (
            <label key={k} className="block text-sm">
              <span className="text-xs text-slate-500">{k}</span>
              {shown.length > 80 || shown.includes("\n")
                ? <textarea readOnly rows={3} value={shown} className={`${field} w-full`} />
                : <input readOnly value={shown} placeholder={v === null ? "not in the text" : ""} className={`${field} w-full`} />}
            </label>
          );
        })}
      </div>
    );
  }
  if (Array.isArray(value)) {
    return (
      <ol className="space-y-2">
        {value.slice(0, 50).map((v, i) => <li key={i} className="rounded-xl border border-slate-100 p-2 dark:border-slate-800"><FormView value={v} path={`${path}${i}.`} /></li>)}
      </ol>
    );
  }
  return <Structured value={value} />;
}

export function StructuredOutput() {
  const [text, setText] = useState("");
  const [rows, setRows] = useState<Row[]>([{ id: 1, name: "title", kind: "string", choices: "", required: true }]);
  const [many, setMany] = useState(false);
  const [own, setOwn] = useState<string | null>(null); // the schema written by hand, if any
  const [state, setState] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [view, setView] = useState<View>("form");
  const [message, setMessage] = useState<string | null>(null);
  const change = (id: number, to: Partial<Row>) => setRows((all) => all.map((r) => (r.id === id ? { ...r, ...to } : r)));

  const problem = (): string | null => {
    if (!text.trim()) return "Write or paste the text first.";
    if (own !== null) {
      try { JSON.parse(own); } catch { return "The shape is not valid JSON."; }
      return own.length > 8000 ? "The shape is longer than 8,000 characters." : null;
    }
    const names = rows.map((r) => r.name.trim());
    if (rows.length === 0 || names.some((n) => !NAME.test(n))) return "Give each field a name that starts with a letter.";
    if (new Set(names).size !== names.length) return "Two fields have the same name.";
    if (rows.some((r) => r.kind === "choice" && !r.choices.split(",").some((c) => c.trim()))) return "Write the possible values, separated by commas.";
    return null;
  };
  const go = () => {
    const wrong = problem();
    setMessage(wrong); setResult(null);
    if (wrong) return;
    setState("queued");
    runJob<Result>("generate_structured_output", { prompt: text.trim(), json_schema: own ?? JSON.stringify(schemaOf(rows, many)) },
      (s, id) => { setState(s); setJob(id); }).then(
      (r) => { setResult(r); setView(many ? "table" : "form"); },
      (e: unknown) => setMessage(own !== null && describe(e).includes("invalid_schema") ? "The Spark does not accept this shape: closed objects, lists, texts, numbers, yes or no and fixed choices only." : describe(e)),
    ).finally(() => { setState(null); setJob(null); });
  };
  const stop = () => { if (job) tool("cancel_job", { job_id: job }).catch((e: unknown) => setMessage(describe(e))); };

  let value: unknown = null;
  if (result?.output_json) { try { value = JSON.parse(result.output_json); } catch { value = null; } }
  const table = tableOf(value);
  return (
    <section aria-label="Structured output" className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-1 text-base font-semibold">Turn a text into fields</h2>
      <p className="mb-3 text-xs text-slate-500">The local model fills the fields; the Spark checks that the answer has exactly the shape you chose. It does not check that the values are right: compare them with the text.</p>
      <textarea aria-label="Text" value={text} maxLength={16000} rows={6} onChange={(e) => setText(e.target.value)} placeholder="Paste a text, for example an invoice, a list or an e-mail" className={`${field} w-full`} />
      {own === null ? (
        <div className="mt-3 space-y-2">
          <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={many} onChange={(e) => setMany(e.target.checked)} />The text holds several records with these fields</label>
          <ul aria-label="Fields" className="space-y-2">
            {rows.map((r, i) => (
              <li key={r.id} className="flex flex-wrap items-center gap-2">
                <input aria-label={`Field ${i + 1} name`} value={r.name} maxLength={64} onChange={(e) => change(r.id, { name: e.target.value })} placeholder="Field name" className={`${field} min-w-0 flex-1`} />
                <select aria-label={`Field ${i + 1} type`} value={r.kind} onChange={(e) => change(r.id, { kind: e.target.value as Kind })} className={field}>
                  {KINDS.map(([k, w]) => <option key={k} value={k}>{w}</option>)}
                </select>
                {r.kind === "choice" && <input aria-label={`Field ${i + 1} values`} value={r.choices} onChange={(e) => change(r.id, { choices: e.target.value })} placeholder="low, medium, high" className={`${field} min-w-0 flex-1`} />}
                <label className="flex items-center gap-1 text-xs"><input type="checkbox" checked={!r.required} onChange={(e) => change(r.id, { required: !e.target.checked })} />may be missing</label>
                <button type="button" aria-label={`Remove field ${i + 1}`} className={button} onClick={() => setRows((all) => all.filter((x) => x.id !== r.id))}>Remove</button>
              </li>
            ))}
          </ul>
          <div className="flex flex-wrap gap-2">
            <button type="button" className={button} disabled={rows.length >= 30} onClick={() => setRows((all) => [...all, { id: Math.max(0, ...all.map((x) => x.id)) + 1, name: "", kind: "string", choices: "", required: true }])}>Add a field</button>
            <button type="button" className={button} onClick={() => setOwn(JSON.stringify(schemaOf(rows, many), null, 2))}>Write the shape as JSON Schema</button>
          </div>
        </div>
      ) : (
        <div className="mt-3 space-y-2">
          <textarea aria-label="JSON Schema" value={own} rows={10} spellCheck={false} onChange={(e) => setOwn(e.target.value)} className={`${field} w-full font-mono text-xs`} />
          <button type="button" className={button} onClick={() => setOwn(null)}>Back to the list of fields</button>
        </div>
      )}
      <div className="mt-3 flex gap-2">
        <button type="button" className={primary} disabled={state !== null} onClick={go}>{state ? `${stateWord(state)}…` : "Fill the fields"}</button>
        {state !== null && <button type="button" className={button} disabled={!job} onClick={stop}>Stop</button>}
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {result && !result.valid && (
        <div role="alert" className="mt-3 text-sm">
          <p>The model's answer did not have the shape you chose, so it is not shown.</p>
          <ul className="list-disc pl-5 text-xs">{result.problems.map((p, i) => <li key={i}>{p}</li>)}</ul>
        </div>
      )}
      {result?.valid && value !== null && (
        <div role="group" aria-label="Result" className="mt-3">
          <div className="mb-2 flex gap-2">
            {(["form", "table", "json"] as View[]).map((v) => (
              <button key={v} type="button" aria-pressed={view === v} className={`${button} ${view === v ? "bg-slate-200 dark:bg-slate-700" : ""}`} onClick={() => setView(v)}>{v === "json" ? "JSON" : v === "form" ? "Form" : "Table"}</button>
            ))}
          </div>
          {view === "form" && <FormView value={value} path="" />}
          {view === "table" && (table.length > 0 ? <Structured value={table} /> : <p className="text-sm">There is nothing to put in a table.</p>)}
          {view === "json" && <pre className="max-h-96 overflow-auto rounded-xl bg-slate-100 p-3 text-xs dark:bg-slate-950">{JSON.stringify(value, null, 2)}</pre>}
          <p className="mt-2 text-xs text-slate-500">{result.model} · {result.attempts === 1 ? "first try" : "second try"}</p>
        </div>
      )}
    </section>
  );
}
