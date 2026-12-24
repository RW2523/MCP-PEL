// A small Markdown renderer for released answers (W2, ADR-0036). It builds React elements only:
// no HTML is parsed or injected (no dangerouslySetInnerHTML), so text from a model can never become
// markup or script. Images are never loaded and links are not followed: a link shows its text and
// its address as plain text, so nothing in an answer makes the browser contact another site.
// Supported: headings, paragraphs, **bold**, *italic*, `code`, fenced code blocks, lists, tables,
// quotes and rules. Anything else stays as written.

import { useState } from "react";
import type { ReactNode } from "react";

const MAX_CHARS = 64_000;

function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  // code first (its content is literal), then links, bold, italic
  const pattern = /(`[^`\n]+`)|(\[([^\]\n]{1,200})\]\(([^)\s]{1,500})\))|(\*\*([^*\n]+)\*\*)|(\*([^*\n]+)\*)|(_([^_\n]+)_)/g;
  let last = 0;
  let n = 0;
  for (const m of text.matchAll(pattern)) {
    const at = m.index ?? 0;
    if (at > last) out.push(text.slice(last, at));
    const k = `${key}-${n++}`;
    if (m[1]) out.push(<code key={k} className="rounded bg-slate-100 px-1 py-0.5 text-[0.9em] dark:bg-slate-800">{m[1].slice(1, -1)}</code>);
    else if (m[2]) out.push(<span key={k}>{m[3]} <span className="text-slate-500 dark:text-slate-400">({m[4]})</span></span>);
    else if (m[5]) out.push(<strong key={k}>{inline(m[6] ?? "", k)}</strong>);
    else if (m[7]) out.push(<em key={k}>{inline(m[8] ?? "", k)}</em>);
    else if (m[9]) out.push(<em key={k}>{m[10]}</em>);
    last = at + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

function CodeBlock({ code, language }: { code: string; language: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    navigator.clipboard?.writeText(code).then(() => setCopied(true), () => undefined);
  };
  return (
    <div className="group relative my-2">
      <div className="flex items-center justify-between rounded-t-xl bg-slate-800 px-3 py-1 text-xs text-slate-300">
        <span>{language || "text"}</span>
        <button type="button" onClick={copy} className="rounded px-2 py-0.5 hover:bg-slate-700">
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto rounded-b-xl bg-slate-900 p-3 text-sm text-slate-100"><code>{code}</code></pre>
    </div>
  );
}

function cells(row: string): string[] {
  return row.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

const isRule = (line: string) => /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$/.test(line);

export function Markdown({ text }: { text: string }) {
  const lines = text.slice(0, MAX_CHARS).replace(/\r\n?/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let k = 0;
  const key = () => `b${k++}`;
  while (i < lines.length) {
    const line = lines[i] ?? "";
    const fence = /^\s*```\s*([\w+-]{0,20})\s*$/.exec(line);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i] ?? "")) body.push(lines[i++] ?? "");
      i++;
      blocks.push(<CodeBlock key={key()} code={body.join("\n")} language={fence[1] ?? ""} />);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const heading = /^(#{1,4})\s+(.*)$/.exec(line);
    if (heading) {
      const level = heading[1]?.length ?? 1;
      const content = inline(heading[2] ?? "", key());
      const style = level <= 2 ? "mt-3 text-base font-semibold" : "mt-2 text-sm font-semibold";
      blocks.push(level <= 2 ? <h3 key={key()} className={style}>{content}</h3> : <h4 key={key()} className={style}>{content}</h4>);
      i++;
      continue;
    }
    if (/^\s*([-*_])\s*\1\s*\1[\s\-*_]*$/.test(line)) {
      blocks.push(<hr key={key()} className="my-3 border-slate-200 dark:border-slate-700" />);
      i++;
      continue;
    }
    if (line.includes("|") && isRule(lines[i + 1] ?? "")) {
      const head = cells(line);
      const rows: string[][] = [];
      i += 2;
      while (i < lines.length && (lines[i] ?? "").includes("|") && (lines[i] ?? "").trim()) rows.push(cells(lines[i++] ?? ""));
      blocks.push(
        <div key={key()} className="my-2 overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead>
              <tr>{head.map((c, j) => <th key={j} className="border-b border-slate-300 px-2 py-1 font-semibold dark:border-slate-600">{inline(c, `h${j}`)}</th>)}</tr>
            </thead>
            <tbody>
              {rows.map((r, j) => (
                <tr key={j} className="border-b border-slate-100 dark:border-slate-800">
                  {head.map((_, c) => <td key={c} className="px-2 py-1 align-top">{inline(r[c] ?? "", `c${j}-${c}`)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (/^\s*>/.test(line)) {
      const quoted: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i] ?? "")) quoted.push((lines[i++] ?? "").replace(/^\s*>\s?/, ""));
      blocks.push(<blockquote key={key()} className="my-2 border-l-4 border-slate-300 pl-3 text-slate-600 dark:border-slate-600 dark:text-slate-300">{inline(quoted.join(" "), key())}</blockquote>);
      continue;
    }
    const bullet = /^\s*([-*+]|\d{1,3}[.)])\s+/;
    if (bullet.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const items: string[] = [];
      while (i < lines.length && bullet.test(lines[i] ?? "")) items.push((lines[i++] ?? "").replace(bullet, ""));
      const list = items.map((item, j) => <li key={j}>{inline(item, `l${j}`)}</li>);
      blocks.push(ordered ? <ol key={key()} className="my-2 list-decimal space-y-1 pl-6">{list}</ol> : <ul key={key()} className="my-2 list-disc space-y-1 pl-6">{list}</ul>);
      continue;
    }
    const paragraph: string[] = [];
    while (i < lines.length && (lines[i] ?? "").trim() && !/^\s*(```|#{1,4}\s|>|[-*+]\s|\d{1,3}[.)]\s)/.test(lines[i] ?? "")) {
      if ((lines[i] ?? "").includes("|") && isRule(lines[i + 1] ?? "")) break;
      paragraph.push(lines[i++] ?? "");
    }
    if (paragraph.length === 0) paragraph.push(lines[i++] ?? "");
    blocks.push(<p key={key()} className="my-2 whitespace-pre-wrap">{inline(paragraph.join("\n"), key())}</p>);
  }
  return <div className="text-sm leading-relaxed">{blocks}</div>;
}
