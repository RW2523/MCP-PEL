// A released result shown as plain text, lists and tables: never as markup (W2, ADR-0036).

import type { ReactNode } from "react";

import { Markdown } from "./markdown";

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
