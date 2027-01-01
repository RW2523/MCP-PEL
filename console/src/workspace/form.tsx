// A form for any tool, made from the tool's own input schema (ADR-0060). What a person fills in is
// checked again on the Spark; a list of their own files, documents and jobs replaces typing an id.

import { useEffect, useMemo, useState } from "react";

import { tool, type InputSchema, type Tool } from "./api";
import { button, field, primary } from "./tools";

export type Leaf = { path: string; schema: InputSchema; required: boolean };
type Option = { id: string; text: string };

/** Inputs the workspace sets itself, or that come from the file picker. */
const NOT_ASKED = new Set(["wait_seconds", "idempotency_key", "content_base64"]);

export function leavesOf(schema: InputSchema, prefix = "", needed = true): Leaf[] {
  const required = new Set(schema.required ?? []);
  return Object.entries(schema.properties ?? {}).flatMap(([name, child]) => {
    if (NOT_ASKED.has(name)) return [];
    const must = needed && required.has(name);
    if (child.type === "object" && child.properties) return leavesOf(child, `${prefix}${name}.`, must);
    return [{ path: `${prefix}${name}`, schema: child, required: must }];
  });
}

const LISTS: Record<string, { tool: string; rows: string; id: string; text: (r: Record<string, unknown>) => string }> = {
  art: { tool: "list_artifacts", rows: "artifacts", id: "artifact_id", text: (r) => `${String(r.media_type).split(/[./]/).pop()} · ${Math.max(1, Math.round(Number(r.size_bytes) / 1024))} KB · ${String(r.label)}` },
  doc: { tool: "list_documents", rows: "documents", id: "document_id", text: (r) => `${String(r.chunks)} parts · ${String(r.label)}` },
  col: { tool: "list_collections", rows: "collections", id: "collection_id", text: (r) => String(r.name) },
  job: { tool: "list_my_jobs", rows: "jobs", id: "job_id", text: (r) => `${String(r.tool).replaceAll("_", " ")} · ${String(r.state)}` },
  sch: { tool: "list_schedules", rows: "schedules", id: "schedule_id", text: (r) => `${String(r.capability).replaceAll("_", " ")} · ${String(r.status)}` },
};

function idKind(schema: InputSchema): string | null {
  const target = schema.type === "array" ? schema.items : schema;
  return /^\^(art|doc|col|job|sch)-\[0-9a-f\]\{32\}\$$/.exec(target?.pattern ?? "")?.[1] ?? null;
}

function at(args: Record<string, unknown>, path: string): unknown {
  return path.split(".").reduce<unknown>((here, name) => (typeof here === "object" && here !== null ? (here as Record<string, unknown>)[name] : undefined), args);
}

function put(args: Record<string, unknown>, path: string, value: unknown): void {
  const names = path.split(".");
  const last = names.pop() as string;
  let here = args;
  for (const name of names) here = (here[name] ??= {}) as Record<string, unknown>;
  here[last] = value;
}

function shownAs(value: unknown): string {
  if (value === undefined || value === null) return "";
  if (Array.isArray(value)) return value.join("\n");
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** The text of one input as its schema's type; undefined when empty, or a message when it is wrong. */
function read(leaf: Leaf, text: string): { value?: unknown; wrong?: string } {
  const said = text.trim();
  if (!said) return leaf.required ? { wrong: "needed" } : {};
  const { type } = leaf.schema;
  if (type === "integer" || type === "number") {
    const n = Number(said);
    const whole = type === "number" || Number.isInteger(n);
    const { minimum: low = -Infinity, maximum: high = Infinity } = leaf.schema;
    return Number.isFinite(n) && whole && n >= low && n <= high ? { value: n } : { wrong: `a number${low > -Infinity ? ` from ${low}` : ""}${high < Infinity ? ` to ${high}` : ""}` };
  }
  if (type === "boolean") return { value: said === "true" };
  if (type === "array") return { value: said.split("\n").map((s) => s.trim()).filter(Boolean) };
  if (type === "string") {
    if (leaf.schema.pattern && !new RegExp(leaf.schema.pattern, "u").test(said)) return { wrong: "not in the right form" };
    return { value: said };
  }
  try { return { value: JSON.parse(said) as unknown }; } catch { return { wrong: "JSON" }; }
}

const words = (path: string) => (path.split(".").pop() ?? path).replace(/_ids?$/, "").replaceAll("_", " ");
const title = (path: string) => { const w = words(path); return w.charAt(0).toUpperCase() + w.slice(1); };

export function ToolForm({ about, initial, action, busy, onRun, onCancel }: {
  about: Tool; initial?: Record<string, unknown> | undefined; action: string; busy: boolean;
  onRun: (args: Record<string, unknown>) => void; onCancel?: () => void;
}) {
  const leaves = useMemo(() => leavesOf(about.input_schema), [about]);
  const [texts, setTexts] = useState<Record<string, string>>(() => Object.fromEntries(leaves.map((l) => {
    const only = l.required && l.schema.enum?.length === 1 ? l.schema.enum[0] : undefined;
    return [l.path, shownAs(at(initial ?? {}, l.path) ?? only)];
  })));
  const [wrong, setWrong] = useState<Record<string, string>>({});
  const [lists, setLists] = useState<Record<string, Option[]>>({});
  useEffect(() => {
    for (const kind of new Set(leaves.map((l) => idKind(l.schema)).filter((k): k is string => k !== null))) {
      const from = LISTS[kind];
      if (!from) continue;
      tool<Record<string, Record<string, unknown>[]>>(from.tool).then(
        (r) => setLists((have) => ({ ...have, [kind]: (r[from.rows] ?? []).map((row) => ({ id: String(row[from.id]), text: `${from.text(row)} · …${String(row[from.id]).slice(-4)}` })) })),
        () => setLists((have) => ({ ...have, [kind]: [] })),
      );
    }
  }, [leaves]);
  const set = (path: string, text: string) => { setTexts((t) => ({ ...t, [path]: text })); setWrong((w) => { const { [path]: _, ...rest } = w; return rest; }); };
  const run = () => {
    const args: Record<string, unknown> = {};
    const bad: Record<string, string> = {};
    for (const leaf of leaves) {
      const got = read(leaf, texts[leaf.path] ?? "");
      if (got.wrong) bad[leaf.path] = got.wrong;
      else if (got.value !== undefined) put(args, leaf.path, got.value);
    }
    setWrong(bad);
    if (Object.keys(bad).length === 0) onRun(args);
  };
  const input = (leaf: Leaf) => {
    const { schema, path } = leaf;
    const text = texts[path] ?? "";
    const common = { "aria-label": title(path), "aria-invalid": path in wrong, className: `${field} w-full` };
    const kind = idKind(schema);
    if (kind !== null) {
      const options = lists[kind];
      if (options === undefined) return <p className="text-sm text-slate-500">Loading your list…</p>;
      const chosen = new Set(text.split("\n").filter(Boolean));
      const all = [...options, ...[...chosen].filter((id) => !options.some((o) => o.id === id)).map((id) => ({ id, text: id }))];
      if (all.length === 0) return <p className="text-sm text-slate-500">You have none yet.</p>;
      if (schema.type !== "array") {
        return <select {...common} value={text} onChange={(e) => set(path, e.target.value)}><option value="">Choose…</option>{all.map((o) => <option key={o.id} value={o.id}>{o.text}</option>)}</select>;
      }
      return (
        <div role="group" aria-label={title(path)} className="max-h-40 space-y-1 overflow-y-auto rounded-xl border border-slate-300 p-2 dark:border-slate-700">
          {all.map((o) => (
            <label key={o.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={chosen.has(o.id)} onChange={(e) => { if (e.target.checked) chosen.add(o.id); else chosen.delete(o.id); set(path, [...chosen].join("\n")); }} />{o.text}
            </label>
          ))}
        </div>
      );
    }
    if (schema.enum) return <select {...common} value={text} onChange={(e) => set(path, e.target.value)}><option value="">{leaf.required ? "Choose…" : "Usual"}</option>{schema.enum.map((v) => <option key={String(v)} value={String(v)}>{String(v).replaceAll("_", " ")}</option>)}</select>;
    if (schema.type === "boolean") return <select {...common} value={text} onChange={(e) => set(path, e.target.value)}><option value="">{leaf.required ? "Choose…" : "Usual"}</option><option value="true">yes</option><option value="false">no</option></select>;
    if (schema.type === "integer" || schema.type === "number") return <input {...common} type="number" value={text} min={schema.minimum} max={schema.maximum} onChange={(e) => set(path, e.target.value)} />;
    if (schema.type === "string" && (schema.maxLength ?? 999) <= 200) return <input {...common} value={text} maxLength={schema.maxLength} onChange={(e) => set(path, e.target.value)} />;
    const hint = schema.type === "array" ? "One per line" : schema.type === "string" ? undefined : "JSON";
    return <textarea {...common} rows={3} placeholder={hint} maxLength={schema.type === "string" ? schema.maxLength : undefined} value={text} onChange={(e) => set(path, e.target.value)} />;
  };
  const main = leaves.filter((l) => l.required || at(initial ?? {}, l.path) !== undefined);
  const extra = leaves.filter((l) => !main.includes(l));
  const row = (leaf: Leaf) => (
    <div key={leaf.path} className="grid gap-1 sm:grid-cols-[9rem_1fr] sm:items-start">
      <span className="pt-2 text-sm font-medium">{title(leaf.path)}{!leaf.required && <span className="font-normal text-slate-500"> (optional)</span>}</span>
      <div className="min-w-0">{input(leaf)}{wrong[leaf.path] && <p role="alert" className="mt-1 text-xs text-rose-700 dark:text-rose-300">{wrong[leaf.path] === "needed" ? "This is needed." : `This must be ${wrong[leaf.path]}.`}</p>}</div>
    </div>
  );
  return (
    <div className="space-y-3">
      {leaves.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-300">This tool needs no input.</p>}
      {main.map(row)}
      {extra.length > 0 && (main.length === 0 ? extra.map(row) : (
        <details><summary className="cursor-pointer text-sm text-slate-600 dark:text-slate-300">More choices</summary><div className="mt-2 space-y-3">{extra.map(row)}</div></details>
      ))}
      <div className="flex gap-2">
        <button type="button" className={primary} disabled={busy} onClick={run}>{busy ? "Starting…" : action}</button>
        {onCancel && <button type="button" className={button} onClick={onCancel}>Cancel</button>}
      </div>
    </div>
  );
}
