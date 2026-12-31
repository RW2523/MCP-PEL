// Knowledge (W3, ADR-0037): a person's files, searchable documents, knowledge graphs, cited
// answers and images. Every action is one tool call through the workspace's relay, which asks
// the gateway under the same policies as an MCP host; long work runs as the person's own jobs.
// Raw file content is never shown here: it opens in the managed viewer (separate sign-in).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { ApiError, describe, tool } from "./api";
import { Markdown } from "./markdown";
import { Collections, Found, Reading, STRATEGIES, type Group, type Retrieval } from "./reading";
import { VideoTools } from "./recorded";
import { MAX_WAV_BYTES, fileToWav } from "./sound";
import { button, field, primary, runJob, shared, stateWord } from "./tools";
import { VOICE_NAMES } from "./voice";

type Artifact = { artifact_id: string; media_type: string; size_bytes: number; label: string; expires_at: string };
type Document = { document_id: string; label: string; owned: boolean; chunks: number; shared_roles: string[] };
type GraphInfo = { document_id: string; entities: number; relations: number; chunks_read: number; chunks_total: number; outdated: boolean };
type Entity = { name: string; kind: string; mentions: number; documents: string[] };
type Relation = { subject: string; predicate: string; object: string; document_id: string; chunk: number; evidence: string };
type Statement = Relation & { denied: boolean };
type Contradiction = { kind: "denied" | "opposite" | "different_value"; first: Statement; second: Statement };
type Graph = {
  graphs: GraphInfo[]; entities: Entity[]; relations: Relation[]; contradictions: Contradiction[];
  truncated: { graphs: boolean; entities: boolean; relations: boolean; contradictions: boolean };
};

const TYPES: Record<string, string> = {
  txt: "text/plain", md: "text/plain", pdf: "application/pdf", png: "image/png",
  jpeg: "image/jpeg", jpg: "image/jpeg",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
};
const SOUNDS = new Set(["wav", "mp3", "m4a", "aac", "ogg", "opus", "flac", "webm"]);
const SHORT: Record<string, string> = { ...Object.fromEntries(Object.entries(TYPES).map(([k, v]) => [v, k.toUpperCase()])), "audio/wav": "Sound", "video/mp4": "Video" };
const VIDEOS = new Set(["mp4", "m4v", "mov"]); // one family of files; the Spark rebuilds each as MP4 (ADR-0051)
const MAX_VIDEO_BYTES = 16 * 1024 * 1024;
const PICTURES = new Set(["image/png", "image/jpeg"]);
const DOCUMENT_TYPES = new Set(Object.values(TYPES).filter((t) => !PICTURES.has(t)));
function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function short(id: string): string {
  return `${id.slice(0, 8)}…${id.slice(-4)}`;
}

function base64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(new Error("unreadable"));
    reader.readAsDataURL(file);
  });
}

// --- files --------------------------------------------------------------------------------

/** ``onChanged``: a file came or went, so every list on this screen is asked for again. */
function Files({ version, onChanged, sound, video, look }: { version: number; onChanged: () => void; sound: boolean; video: boolean; look: boolean }) {
  const [opened, setOpened] = useState<string | null>(null);
  const [files, setFiles] = useState<Artifact[] | null>(null);
  const [label, setLabel] = useState("L2");
  const [busy, setBusy] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const [summary, setSummary] = useState<Record<string, unknown> | null>(null);
  const load = useCallback(() => {
    shared<{ artifacts: Artifact[] }>("list_artifacts").then((r) => setFiles(r.artifacts), (e: unknown) => setMessage(describe(e)));
  }, []);
  useEffect(load, [load, version]);
  const mark = (id: string, state: string | null) => setBusy((b) => {
    const next = { ...b };
    if (state === null) delete next[id];
    else next[id] = state;
    return next;
  });

  const upload = async (file: File | undefined) => {
    if (!file) return;
    const ending = file.name.split(".").pop()?.toLowerCase() ?? "";
    if (sound && SOUNDS.has(ending)) {
      // Converted here to the one plain format the Spark accepts (ADR-0050): nothing decodes it there.
      if (file.size > 30_000_000) return setMessage("This recording is larger than 30 MB.");
      setMessage("Preparing the recording…");
      try {
        const wav = await fileToWav(file);
        if (wav.size > MAX_WAV_BYTES) return setMessage("This recording is longer than about 2 minutes 15 seconds. Cut it into parts.");
        await tool("store_artifact", { media_type: "audio/wav", content_base64: await base64(wav), label });
        setMessage(`Stored ${file.name}.`);
        onChanged();
      } catch (e) {
        setMessage(e instanceof ApiError ? describe(e) : "This browser cannot read that sound file.");
      }
      return;
    }
    if (video && VIDEOS.has(ending)) {
      if (file.size > MAX_VIDEO_BYTES) return setMessage("This video is larger than 16 MB. Cut it or save it smaller first.");
      setMessage("Uploading the video…");
      try {
        const kept = await tool<Artifact>("store_artifact", { media_type: "video/mp4", content_base64: await base64(file), label });
        setMessage(`Stored ${file.name}, without its place and other hidden details.`);
        setOpened(kept.artifact_id);
        onChanged();
      } catch (e) {
        setMessage(e instanceof ApiError && e.status === 422 ? "This video cannot be used: it must be an MP4 or MOV file (H.264 or H.265) of up to 10 minutes." : describe(e));
      }
      return;
    }
    const type = file.type && Object.values(TYPES).includes(file.type) ? file.type : TYPES[file.name.split(".").pop()?.toLowerCase() ?? ""];
    if (!type) return setMessage("This file type is not supported: use text, PDF, Word, Excel, PowerPoint, PNG or JPEG.");
    if (file.size > 4_400_000) return setMessage("This file is larger than 4.4 MB.");
    setMessage("Uploading…");
    try {
      await tool("store_artifact", { media_type: type, content_base64: await base64(file), label });
      setMessage(`Stored ${file.name}.`);
      onChanged();
    } catch (e) {
      setMessage(describe(e));
    }
  };
  const index = (a: Artifact) => {
    mark(a.artifact_id, "queued");
    runJob<{ document_id: string; chunks: number }>("index_document", { artifact_id: a.artifact_id }, (s) => mark(a.artifact_id, s)).then(
      (r) => { setMessage(`Searchable now: ${r.chunks} parts.`); onChanged(); },
      (e: unknown) => setMessage(describe(e)),
    ).finally(() => mark(a.artifact_id, null));
  };
  const analyze = (a: Artifact, describePicture = false) => {
    mark(a.artifact_id, "queued");
    const run = describePicture
      ? runJob<Record<string, unknown>>("analyze_image", { artifact_id: a.artifact_id, task: "describe" }, (s) => mark(a.artifact_id, s))
      : runJob<Record<string, unknown>>("analyze_document", { artifact_id: a.artifact_id }, (s) => mark(a.artifact_id, s));
    run.then(setSummary, (e: unknown) => setMessage(describe(e))).finally(() => mark(a.artifact_id, null));
  };
  const transcribe = (a: Artifact) => {
    mark(a.artifact_id, "queued");
    runJob<Record<string, unknown>>("transcribe_audio", { artifact_id: a.artifact_id }, (s) => mark(a.artifact_id, s)).then(
      (r) => setSummary({ ...r, text: r.text ? r.text : "No speech was found.", heard: true }), (e: unknown) => setMessage(describe(e)),
    ).finally(() => mark(a.artifact_id, null));
  };
  const remove = (a: Artifact) => {
    if (!window.confirm("Delete this file from the Spark? This cannot be undone.")) return;
    tool("delete_artifact", { artifact_id: a.artifact_id }).then(onChanged, (e: unknown) => setMessage(describe(e)));
  };

  return (
    <Card title="Your files">
      <div className="flex flex-wrap items-center gap-2">
        <label className="text-sm">
          <span className="mr-2">Label</span>
          <select aria-label="Label" value={label} onChange={(e) => setLabel(e.target.value)} className={field}>
            <option value="L1">L1 internal</option>
            <option value="L2">L2 confidential</option>
            <option value="L3">L3 restricted (never shown to a model)</option>
          </select>
        </label>
        <label className={`${primary} cursor-pointer`}>
          Upload a file
          <input type="file" className="sr-only" accept={`.txt,.md,.pdf,.docx,.xlsx,.pptx,.png,.jpg,.jpeg${video ? [...VIDEOS].map((s) => `,.${s}`).join("") : ""}${sound ? [...SOUNDS].map((s) => `,.${s}`).join("") : ""}`} onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = ""; // so that choosing the same file again is a change too
            void upload(file);
          }} />
        </label>
        <a href="../viewer/" className="text-sm text-indigo-700 underline dark:text-indigo-300">Open or download in the managed viewer</a>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      <ul className="mt-3 divide-y divide-slate-100 dark:divide-slate-800">
        {files === null && <li className="py-2 text-sm">Loading…</li>}
        {files?.length === 0 && <li className="py-2 text-sm text-slate-500">No file yet.</li>}
        {files?.map((a) => (
          <li key={a.artifact_id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <div className="text-sm">
              <code>{short(a.artifact_id)}</code> <span className="text-slate-500">{SHORT[a.media_type] ?? a.media_type}</span>{" "}
              <span className="text-slate-500">{Math.max(1, Math.round(a.size_bytes / 1024))} KB · {a.label} · kept until {a.expires_at.slice(0, 10)}</span>
            </div>
            <div className="flex flex-wrap gap-2">
              {busy[a.artifact_id] ? (
                <span role="status" className="text-sm">{busy[a.artifact_id]}…</span>
              ) : (
                <>
                  {(a.media_type === "text/plain" || DOCUMENT_TYPES.has(a.media_type)) && a.label !== "L3" && (
                    <button type="button" className={button} onClick={() => index(a)}>Make searchable</button>
                  )}
                  {sound && a.media_type === "audio/wav" && a.label !== "L3" && (
                    <button type="button" className={button} onClick={() => transcribe(a)}>Write down</button>
                  )}
                  {video && a.media_type === "video/mp4" && (
                    <button type="button" className={button} aria-expanded={opened === a.artifact_id} onClick={() => setOpened(opened === a.artifact_id ? null : a.artifact_id)}>Work with it</button>
                  )}
                  {a.media_type === "image/png" && a.label !== "L3" && (
                    <button type="button" className={button} onClick={() => analyze(a, true)}>Analyze</button>
                  )}
                  {a.media_type !== "text/plain" && (PICTURES.has(a.media_type) || DOCUMENT_TYPES.has(a.media_type)) && a.label !== "L3" && (
                    <button type="button" className={button} onClick={() => analyze(a)}>{PICTURES.has(a.media_type) ? "Read text" : "Analyze"}</button>
                  )}
                  <button type="button" className={`${button} text-rose-800 dark:text-rose-200`} onClick={() => remove(a)}>Delete</button>
                </>
              )}
            </div>
            {video && opened === a.artifact_id && a.media_type === "video/mp4" && <VideoTools id={a.artifact_id} analyze={look && a.label !== "L3"} onMade={onChanged} />}
          </li>
        ))}
      </ul>
      {summary && (
        <div className="mt-3 rounded-xl border border-slate-200 p-3 dark:border-slate-700">
          <p className="mb-1 text-xs font-semibold">Analysis</p>
          {summary.heard === true && <p className="mb-1 text-xs">A local model wrote down this recording. It can mishear: check names and numbers.</p>}
          {summary.model_read === true && <p className="mb-1 text-xs">A local model read this from a picture. It can contain mistakes: check important details.</p>}
          {typeof summary.unread_pages === "number" && summary.unread_pages > 0 && <p className="mb-1 text-xs">Pages without readable text, left out: {summary.unread_pages}.</p>}
          {typeof summary.text === "string" && <Markdown text={summary.text} />}
          {typeof summary.description === "string" && <Markdown text={summary.description} />}
          <p className="text-xs text-slate-500">
            {Object.entries(summary).filter(([k, v]) => typeof v === "number" || (typeof v === "string" && k === "format")).map(([k, v]) => `${k.replaceAll("_", " ")}: ${String(v)}`).join(" · ")}
          </p>
        </div>
      )}
    </Card>
  );
}

/** Statements that cannot both hold as written (ADR-0046), each with its own sentence. */
function Contradictions({ found, more }: { found: Contradiction[]; more: boolean }) {
  if (found.length === 0) return null;
  const why = { denied: "One text states it, another denies it", opposite: "Opposite statements", different_value: "Two different values" };
  return (
    <div role="group" aria-label="Possible contradictions" className="rounded-xl border border-amber-300 bg-amber-50 p-3 text-xs dark:border-amber-700 dark:bg-amber-950">
      <p className="font-semibold">Possible contradictions. Check the sentences: times and contexts can differ.</p>
      <ul className="mt-1 space-y-2">
        {found.map((c, i) => (
          <li key={i}>{why[c.kind]}:
            {[c.first, c.second].map((s, j) => (
              <p key={j}>“{s.evidence}” <span className="text-slate-500">({short(s.document_id)}, part {s.chunk + 1})</span></p>
            ))}
          </li>
        ))}
      </ul>
      {more && <p className="mt-1">There may be more than shown here.</p>}
    </div>
  );
}

// --- documents and graphs ------------------------------------------------------------------

function Documents({ version, onGraph, canDeleteGraph }: { version: number; onGraph: () => void; canDeleteGraph: boolean }) {
  const [documents, setDocuments] = useState<Document[] | null>(null);
  const [graphs, setGraphs] = useState<Record<string, GraphInfo>>({});
  const [busy, setBusy] = useState<Record<string, string>>({});
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => {
    shared<{ documents: Document[] }>("list_documents").then((r) => setDocuments(r.documents), (e: unknown) => setMessage(describe(e)));
    shared<Graph>("query_knowledge_graph").then((g) => setGraphs(Object.fromEntries(g.graphs.map((x) => [x.document_id, x]))), () => setGraphs({}));
  }, []);
  useEffect(load, [load, version]);
  const build = (d: Document) => {
    setBusy((b) => ({ ...b, [d.document_id]: "queued" }));
    runJob<{ entities: number; relations: number; chunks_read: number; chunks_total: number; dropped?: number }>(
      "build_knowledge_graph", { document_id: d.document_id }, (s) => setBusy((b) => ({ ...b, [d.document_id]: s })),
    ).then(
      (r) => { setMessage(`Graph built: ${r.entities} entities, ${r.relations} relations (${r.chunks_read} of ${r.chunks_total} parts read${r.dropped ? `; ${r.dropped} proposed without a sentence that states them, dropped` : ""}).`); load(); onGraph(); },
      (e: unknown) => setMessage(describe(e)),
    ).finally(() => setBusy((b) => { const n = { ...b }; delete n[d.document_id]; return n; }));
  };
  const save = (d: Document) => {
    tool<{ relations: number }>("export_knowledge_graph", { document_id: d.document_id }).then(
      (r) => { setMessage(`Graph saved with ${r.relations} relations as a private JSON file. Open it under Your files, in the managed viewer.`); onGraph(); },
      (e: unknown) => setMessage(describe(e)),
    );
  };
  const dropGraph = (d: Document) => {
    if (!window.confirm("Delete this document's knowledge graph? The document and the file stay; you can build the graph again.")) return;
    tool("delete_knowledge_graph", { document_id: d.document_id }).then(
      () => { setMessage("Graph deleted. The document is still searchable."); onGraph(); }, (e: unknown) => setMessage(describe(e)));
  };
  const remove = (d: Document) => {
    if (!window.confirm("Remove this document from search? Its knowledge graph goes too; the file is kept.")) return;
    tool("delete_document", { document_id: d.document_id }).then(() => { load(); onGraph(); }, (e: unknown) => setMessage(describe(e)));
  };
  return (
    <Card title="Searchable documents">
      {message && <p role="status" className="mb-2 text-sm">{message}</p>}
      {documents === null ? <p className="text-sm">Loading…</p> : documents.length === 0 ? (
        <p className="text-sm text-slate-500">No searchable document yet: upload a file and choose “Make searchable”.</p>
      ) : (
        <ul className="divide-y divide-slate-100 dark:divide-slate-800">
          {documents.map((d) => {
            const g = graphs[d.document_id];
            return (
              <li key={d.document_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                <div>
                  <code>{short(d.document_id)}</code>{" "}
                  <span className="text-slate-500">{d.chunks} parts · {d.label}{d.owned ? "" : " · shared with you"}{d.shared_roles.length ? ` · shared with ${d.shared_roles.join(", ")}` : ""}</span>
                  {g && <span className="ml-2 text-xs text-emerald-800 dark:text-emerald-300">graph: {g.entities} entities, {g.relations} relations{g.outdated ? " (outdated: rebuild to use it)" : ""}</span>}
                </div>
                {d.owned && (
                  <div className="flex gap-2">
                    {busy[d.document_id] ? <span role="status">{busy[d.document_id]}…</span> : (
                      <>
                        <button type="button" className={button} onClick={() => build(d)}>{g ? "Rebuild graph" : "Build graph"}</button>
                        {g && !g.outdated && <button type="button" className={button} onClick={() => save(d)}>Save graph as file</button>}
                        {g && canDeleteGraph && <button type="button" className={button} onClick={() => dropGraph(d)}>Delete graph</button>}
                        <button type="button" className={`${button} text-rose-800 dark:text-rose-200`} onClick={() => remove(d)}>Remove</button>
                      </>
                    )}
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}

/** A small force layout, computed once per graph (no library). */
function layout(nodes: string[], edges: [string, string][], width: number, height: number): Record<string, [number, number]> {
  const at: Record<string, [number, number]> = {};
  nodes.forEach((n, i) => {
    const angle = (2 * Math.PI * i) / Math.max(1, nodes.length);
    at[n] = [width / 2 + (width / 3) * Math.cos(angle), height / 2 + (height / 3) * Math.sin(angle)];
  });
  for (let step = 0; step < 200; step++) {
    const force: Record<string, [number, number]> = Object.fromEntries(nodes.map((n) => [n, [0, 0]]));
    for (const a of nodes) {
      for (const b of nodes) {
        if (a === b) continue;
        const [ax, ay] = at[a] ?? [0, 0];
        const [bx, by] = at[b] ?? [0, 0];
        const dx = ax - bx, dy = ay - by, d2 = Math.max(dx * dx + dy * dy, 25);
        const f = force[a];
        if (f) { f[0] += (dx / d2) * 3000; f[1] += (dy / d2) * 3000; }
      }
    }
    for (const [s, o] of edges) {
      const [sx, sy] = at[s] ?? [0, 0];
      const [ox, oy] = at[o] ?? [0, 0];
      const fs = force[s], fo = force[o];
      if (fs && fo) { fs[0] += (ox - sx) * 0.02; fs[1] += (oy - sy) * 0.02; fo[0] -= (ox - sx) * 0.02; fo[1] -= (oy - sy) * 0.02; }
    }
    for (const n of nodes) {
      const p = at[n], f = force[n];
      if (!p || !f) continue;
      p[0] = Math.min(width - 60, Math.max(60, p[0] + Math.max(-10, Math.min(10, f[0]))));
      p[1] = Math.min(height - 20, Math.max(20, p[1] + Math.max(-10, Math.min(10, f[1]))));
    }
  }
  return at;
}

function GraphView({ relations }: { relations: Relation[] }) {
  const width = 720, height = 420;
  const nodes = useMemo(() => [...new Set(relations.flatMap((r) => [r.subject, r.object]))].slice(0, 40), [relations]);
  const edges = useMemo(() => relations.filter((r) => nodes.includes(r.subject) && nodes.includes(r.object)).slice(0, 80), [relations, nodes]);
  const at = useMemo(() => layout(nodes, edges.map((e) => [e.subject, e.object]), width, height), [nodes, edges]);
  if (nodes.length === 0) return <p className="text-sm text-slate-500">No relation to draw.</p>;
  return (
    <svg role="img" aria-label="Knowledge graph" viewBox={`0 0 ${width} ${height}`} className="h-auto w-full rounded-xl bg-slate-50 dark:bg-slate-950">
      {edges.map((e, i) => {
        const [x1, y1] = at[e.subject] ?? [0, 0];
        const [x2, y2] = at[e.object] ?? [0, 0];
        return (
          <g key={i}>
            <line x1={x1} y1={y1} x2={x2} y2={y2} className="stroke-slate-400 dark:stroke-slate-600" strokeWidth={1.2} />
            <text x={(x1 + x2) / 2} y={(y1 + y2) / 2 - 3} textAnchor="middle" className="fill-slate-500 text-[10px]">{e.predicate}</text>
          </g>
        );
      })}
      {nodes.map((n) => {
        const [x, y] = at[n] ?? [0, 0];
        return (
          <g key={n}>
            <circle cx={x} cy={y} r={6} className="fill-indigo-500" />
            <text x={x} y={y - 9} textAnchor="middle" className="fill-slate-800 text-[11px] font-medium dark:fill-slate-100">{n.length > 28 ? `${n.slice(0, 27)}…` : n}</text>
          </g>
        );
      })}
    </svg>
  );
}

function GraphExplorer({ version }: { version: number }) {
  const [entity, setEntity] = useState("");
  const [depth, setDepth] = useState(1);
  const [graph, setGraph] = useState<Graph | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const asked = useRef<[string, number]>(["", 1]);
  const look = useCallback((name: string, hops: number) => {
    asked.current = [name, hops];
    const args: Record<string, unknown> = name.trim() ? { entity: name.trim(), depth: hops } : {};
    shared<Graph>("query_knowledge_graph", args).then(setGraph, (e: unknown) => setMessage(describe(e)));
  }, []);
  // After a change on this screen the same question is asked again, not the whole graph.
  useEffect(() => {
    look(...asked.current);
  }, [look, version]);
  return (
    <Card title="Knowledge graph">
      <div className="flex flex-wrap gap-2">
        <input aria-label="Entity" value={entity} maxLength={120} onChange={(e) => setEntity(e.target.value)} placeholder="An entity, for example a person or a company"
          onKeyDown={(e) => e.key === "Enter" && look(entity, depth)} className={`${field} min-w-0 flex-1`} />
        <select aria-label="Depth" value={depth} onChange={(e) => setDepth(Number(e.target.value))} className={field}>
          <option value={1}>Direct relations</option>
          <option value={2}>Two steps</option>
        </select>
        <button type="button" className={button} onClick={() => look(entity, depth)}>Look up</button>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {graph && (
        <div className="mt-3 space-y-3">
          <GraphView relations={graph.relations} />
          {(graph.truncated.entities || graph.truncated.relations || graph.truncated.graphs) && (
            <p role="note" className="text-xs text-amber-800 dark:text-amber-200">Cut off: there is more than shown here. Look up one entity to narrow it down.</p>
          )}
          <Contradictions found={graph.contradictions} more={graph.truncated.contradictions} />
          {graph.entities.length > 0 && (
            <p className="flex flex-wrap gap-1">
              {graph.entities.slice(0, 30).map((e) => (
                <button key={`${e.name}-${e.kind}`} type="button" onClick={() => { setEntity(e.name); look(e.name, depth); }}
                  className="rounded-full bg-slate-200 px-2 py-0.5 text-xs dark:bg-slate-800">{e.name} <span className="text-slate-500">{e.kind}</span></button>
              ))}
            </p>
          )}
          {graph.relations.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead><tr><th className="py-1 pr-2">Subject</th><th className="pr-2">Relation</th><th className="pr-2">Object</th><th className="pr-2">Stated by</th><th>Source</th></tr></thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {graph.relations.map((r, i) => (
                    <tr key={i}><td className="py-1 pr-2">{r.subject}</td><td className="pr-2">{r.predicate}</td><td className="pr-2">{r.object}</td><td className="pr-2">“{r.evidence}”</td><td><code>{short(r.document_id)}</code> part {r.chunk + 1}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {graph.graphs.length === 0 && <p className="text-sm text-slate-500">No graph yet: build one from a searchable document.</p>}
        </div>
      )}
    </Card>
  );
}

// --- questions ----------------------------------------------------------------------------

type Excerpt = { n: number; document_id: string; chunk: number; excerpt: string | null };
type Fact = { n: number; subject: string; predicate: string; object: string; document_id: string; chunk: number; evidence?: string };
type Answered = {
  answer: string | null; grounded: boolean; citations: (Excerpt | number)[]; sources: Excerpt[]; facts?: Fact[];
  disputed?: boolean; contradictions?: Contradiction[]; truncated?: { facts: boolean; contradictions: boolean; documents: number };
  retrieval?: Retrieval;
};
type Hits = { results: (Excerpt & { score: number; label: string })[]; retrieval?: Retrieval };

type How = "graph" | "documents" | "search";

function Ask({ tools, version }: { tools: Set<string>; version: number }) {
  const offered: [How, string, string][] = [
    ["graph", "answer_from_graph", "Answer from the knowledge graph"],
    ["documents", "answer_from_documents", "Answer from document excerpts"],
    ["search", "search_documents", "Search only"],
  ];
  const ways = offered.filter(([, name]) => tools.has(name));
  const [question, setQuestion] = useState("");
  const [how, setHow] = useState<How>(ways[0]?.[0] ?? "documents");
  const [strategy, setStrategy] = useState("auto");
  const [group, setGroup] = useState("");
  const [groups, setGroups] = useState<Group[]>([]);
  useEffect(() => {
    if (!tools.has("list_collections")) return;
    shared<{ collections: Group[] }>("list_collections").then((r) => {
      setGroups(r.collections);
      setGroup((g) => (r.collections.some((c) => c.collection_id === g) ? g : "")); // it may be deleted
    }, () => undefined);
  }, [tools, version]);
  const [state, setState] = useState<string | null>(null);
  const [answer, setAnswer] = useState<Answered | null>(null);
  const [hits, setHits] = useState<Hits | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const go = () => {
    const q = question.trim();
    if (!q) return;
    setAnswer(null); setHits(null); setMessage(null); setState("queued");
    const done = () => setState(null);
    const within = group ? { collection_id: group } : {};
    const by = how === "graph" || strategy === "auto" ? within : { ...within, strategy };
    if (how === "search") {
      runJob<Hits>("search_documents", { query: q, ...by }, setState).then(setHits, (e: unknown) => setMessage(describe(e))).finally(done);
    } else {
      runJob<Answered>(how === "graph" ? "answer_from_graph" : "answer_from_documents", { question: q, ...by }, setState)
        .then(setAnswer, (e: unknown) => setMessage(describe(e))).finally(done);
    }
  };
  const cited = new Set((answer?.citations ?? []).map((c) => (typeof c === "number" ? c : c.n)));
  return (
    <Card title="Ask your documents">
      <div className="flex flex-wrap gap-2">
        <input aria-label="Question" value={question} maxLength={500} onChange={(e) => setQuestion(e.target.value)} onKeyDown={(e) => e.key === "Enter" && go()}
          placeholder="For example: who works for which company?" className={`${field} min-w-0 flex-1`} />
        <select aria-label="Answer from" value={how} onChange={(e) => setHow(e.target.value as How)} className={field}>
          {ways.map(([value, , words]) => <option key={value} value={value}>{words}</option>)}
        </select>
        {groups.length > 0 && (
          <select aria-label="Search in" value={group} onChange={(e) => setGroup(e.target.value)} className={field}>
            <option value="">All my documents</option>
            {groups.map((g) => <option key={g.collection_id} value={g.collection_id}>Collection: {g.name}</option>)}
          </select>
        )}
        {how !== "graph" && (
          <select aria-label="Way of searching" value={strategy} onChange={(e) => setStrategy(e.target.value)} className={field}>
            {STRATEGIES.map(([value, words]) => <option key={value} value={value}>{words}</option>)}
          </select>
        )}
        <button type="button" className={primary} onClick={go} disabled={state !== null}>{state ? `${stateWord(state)}…` : "Ask"}</button>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {answer && (
        <div className="mt-3 space-y-2" aria-label="Cited answer">
          {answer.answer ? (
            <>
              <Markdown text={answer.answer} />
              <p className="text-xs text-emerald-800 dark:text-emerald-300">Every citation and number traced to what it cites.</p>
            </>
          ) : (
            <p className="text-sm">No answer could be traced to your documents, so none is shown. The material found is below.</p>
          )}
          <Found how={answer.retrieval} />
          {answer.disputed && <p role="note" className="text-sm font-semibold text-amber-800 dark:text-amber-200">Disputed: your documents also say something that contradicts this answer.</p>}
          {answer.truncated && (answer.truncated.facts || answer.truncated.documents > 0) && (
            <p role="note" className="text-xs text-amber-800 dark:text-amber-200">
              {answer.truncated.facts && "Not every matching fact was used. "}
              {answer.truncated.documents > 0 && `${answer.truncated.documents} long document(s) were only partly read into the graph.`}
            </p>
          )}
          <Contradictions found={answer.contradictions ?? []} more={answer.truncated?.contradictions ?? false} />
          <ol className="space-y-1 text-xs">
            {(answer.facts ?? []).map((f) => (
              <li key={`f${f.n}`} className={cited.has(f.n) ? "font-semibold" : ""}>[{f.n}] {f.subject} — {f.predicate} — {f.object} <span className="text-slate-500">({short(f.document_id)}, part {f.chunk + 1})</span></li>
            ))}
            {answer.sources.map((s) => (
              <li key={`s${s.n}`} className={cited.has(s.n) ? "font-semibold" : ""}>[{s.n}] “{s.excerpt}” <span className="text-slate-500">({short(s.document_id)}, part {s.chunk + 1})</span></li>
            ))}
          </ol>
        </div>
      )}
      {hits && <div className="mt-3"><Found how={hits.retrieval} /></div>}
      {hits && (
        <ol className="mt-3 space-y-2 text-sm">
          {hits.results.length === 0 && <li>Nothing found.</li>}
          {hits.results.map((h, i) => (
            <li key={i}><span className="text-xs text-slate-500">{short(h.document_id)}, part {h.chunk + 1}, {h.label}</span><br />{h.excerpt ?? "(cited by reference only: its label is above L2)"}</li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function Images({ onMade }: { onMade: () => void }) {
  const [prompt, setPrompt] = useState("");
  const [state, setState] = useState<string | null>(null);
  const [made, setMade] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const go = () => {
    if (!prompt.trim()) return;
    setMade(null); setMessage(null); setState("queued");
    runJob<{ artifact_id: string; width: number; height: number }>("generate_image", { prompt: prompt.trim() }, setState)
      .then((r) => { setMade(r.artifact_id); onMade(); }, (e: unknown) => setMessage(describe(e)))
      .finally(() => setState(null));
  };
  return (
    <Card title="Create an image">
      <div className="flex flex-wrap gap-2">
        <input aria-label="Image description" value={prompt} maxLength={500} onChange={(e) => setPrompt(e.target.value)} placeholder="Describe the image" className={`${field} min-w-0 flex-1`} />
        <button type="button" className={primary} onClick={go} disabled={state !== null}>{state ? `${stateWord(state)}…` : "Create"}</button>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {made && <p role="status" className="mt-2 text-sm">Created <code>{short(made)}</code>, stored privately. <a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">See it in the managed viewer</a>.</p>}
      <p className="mt-2 text-xs text-slate-500">Made by the reviewed image template on this Spark (ComfyUI).</p>
    </Card>
  );
}

/** A text spoken with a stock voice, stored as a private WAV file (A1, ADR-0050). */
function Speech({ onMade }: { onMade: () => void }) {
  const [text, setText] = useState("");
  const [voice, setVoice] = useState("us_heart");
  const [state, setState] = useState<string | null>(null);
  const [message, setMessage] = useState<ReactNode>(null);
  const go = () => {
    setMessage(null); setState("queued");
    runJob<{ artifact_id: string; duration_seconds: number }>("generate_audio", { text: text.trim(), voice }, setState).then(
      (r) => {
        setMessage(<>Made {Math.round(r.duration_seconds)} seconds of sound, <code>{short(r.artifact_id)}</code>, stored privately. <a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">Play it in the managed viewer</a>.</>);
        onMade();
      },
      (e: unknown) => setMessage(describe(e)),
    ).finally(() => setState(null));
  };
  return (
    <Card title="Read a text aloud">
      <textarea aria-label="Text to read aloud" value={text} maxLength={2000} rows={3} onChange={(e) => setText(e.target.value)} placeholder="English text" className={`${field} w-full`} />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <select aria-label="Voice" value={voice} onChange={(e) => setVoice(e.target.value)} className={field}>
          {Object.entries(VOICE_NAMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <button type="button" className={primary} onClick={go} disabled={state !== null || !text.trim()}>{state ? `${stateWord(state)}…` : "Make sound file"}</button>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
    </Card>
  );
}

type VideoMade = { artifact_id: string; width: number; height: number; frames: number; fps: number; duration_seconds: number };

function Videos({ tools, version, onMade }: { tools: Set<string>; version: number; onMade: () => void }) {
  const [prompt, setPrompt] = useState("");
  const [start, setStart] = useState("");
  const [images, setImages] = useState<Artifact[]>([]);
  const [aspect, setAspect] = useState("16:9");
  const [resolution, setResolution] = useState("480p");
  const [offered, setOffered] = useState<string[]>(["480p"]);
  const [seconds, setSeconds] = useState(3);
  const [fps, setFps] = useState(24);
  const [job, setJob] = useState<string | null>(null);
  const [state, setState] = useState<string | null>(null);
  const [began, setBegan] = useState(0);
  const [now, setNow] = useState(Date.now());
  const [made, setMade] = useState<VideoMade | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    if (!tools.has("list_video_workflows")) return;
    tool<{ resolutions: string[] }>("list_video_workflows").then((r) => setOffered(r.resolutions), () => setOffered(["480p"]));
  }, [tools]);
  useEffect(() => {
    if (!tools.has("generate_video_from_image")) return;
    shared<{ artifacts: Artifact[] }>("list_artifacts").then(
      (r) => {
        const usable = r.artifacts.filter((a) => a.media_type === "image/png" && a.label !== "L3");
        setImages(usable);
        setStart((s) => (usable.some((a) => a.artifact_id === s) ? s : "")); // it may be deleted
      }, () => undefined);
  }, [tools, version]);
  useEffect(() => {
    if (state === null) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [state]);
  const go = () => {
    if (!prompt.trim()) return;
    setMade(null); setMessage(null); setState("queued"); setBegan(Date.now());
    const args: Record<string, unknown> = { prompt: prompt.trim(), aspect_ratio: aspect, resolution, duration_seconds: seconds, fps };
    const name = start ? "generate_video_from_image" : "generate_video";
    if (start) args.artifact_id = start;
    runJob<VideoMade>(name, args, (s, id) => { setState(s); setJob(id); })
      .then((r) => { setMade(r); onMade(); }, (e: unknown) => setMessage(describe(e)))
      .finally(() => { setState(null); setJob(null); });
  };
  const stop = () => {
    if (job) tool("cancel_job", { job_id: job }).catch((e: unknown) => setMessage(describe(e)));
  };
  return (
    <Card title="Create a video">
      <div className="grid gap-2 sm:grid-cols-2">
        <input aria-label="Video description" value={prompt} maxLength={500} onChange={(e) => setPrompt(e.target.value)} placeholder="Describe the scene and the motion" className={`${field} sm:col-span-2`} />
        {tools.has("generate_video_from_image") && (
          <select aria-label="Start image" value={start} onChange={(e) => setStart(e.target.value)} className={field}>
            <option value="">Start from text only</option>
            {images.map((a) => <option key={a.artifact_id} value={a.artifact_id}>Start from image {short(a.artifact_id)}</option>)}
          </select>
        )}
        <select aria-label="Aspect ratio" value={aspect} onChange={(e) => setAspect(e.target.value)} className={field}>
          <option value="16:9">Landscape 16:9</option><option value="9:16">Portrait 9:16</option><option value="1:1">Square 1:1</option>
        </select>
        <select aria-label="Resolution" value={resolution} onChange={(e) => setResolution(e.target.value)} className={field}>
          {offered.map((r) => <option key={r} value={r}>{r === "480p" ? "480p" : r}</option>)}
        </select>
        <select aria-label="Duration" value={seconds} onChange={(e) => setSeconds(Number(e.target.value))} className={field}>
          {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n} second{n > 1 ? "s" : ""}</option>)}
        </select>
        <select aria-label="Frame rate" value={fps} onChange={(e) => setFps(Number(e.target.value))} className={field}>
          <option value={24}>24 frames a second</option><option value={16}>16 frames a second</option>
        </select>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-2">
        <button type="button" className={primary} onClick={go} disabled={state !== null}>{state ? `${stateWord(state)}…` : "Create video"}</button>
        {state !== null && (
          <>
            <span role="status" className="text-sm">{Math.floor((now - began) / 1000)} s</span>
            <button type="button" className={button} onClick={stop} disabled={!job}>Stop</button>
          </>
        )}
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {made && (
        <p role="status" className="mt-2 text-sm">
          Created <code>{short(made.artifact_id)}</code>: {made.width}×{made.height}, {made.duration_seconds} s at {made.fps} fps, stored privately.{" "}
          <a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">Watch or download it in the managed viewer</a>.
        </p>
      )}
      <p className="mt-2 text-xs text-slate-500">Wan 2.2 (5B, Apache-2.0) on this Spark with a reviewed workflow. A 3-second video takes about a minute and a half. 720p is off on this Spark for now.</p>
    </Card>
  );
}

export function Knowledge({ tools }: { tools: Set<string> }) {
  const [version, setVersion] = useState(0);
  const bump = () => setVersion((v) => v + 1);
  return (
    <div className="space-y-4">
      {tools.has("list_artifacts") && <Files version={version} onChanged={bump} sound={tools.has("transcribe_audio")} video={tools.has("process_video")} look={tools.has("analyze_video")} />}
      {tools.has("list_documents") && <Documents version={version} onGraph={bump} canDeleteGraph={tools.has("delete_knowledge_graph")} />}
      {tools.has("create_collection") && <Collections version={version} onChanged={bump} />}
      {(tools.has("answer_from_graph") || tools.has("answer_from_documents")) && <Ask tools={tools} version={version} />}
      {(tools.has("summarize_documents") || tools.has("compare_documents")) && <Reading tools={tools} version={version} />}
      {tools.has("query_knowledge_graph") && <GraphExplorer version={version} />}
      {tools.has("generate_audio") && <Speech onMade={bump} />}
      {tools.has("generate_image") && <Images onMade={bump} />}
      {tools.has("generate_video") && <Videos tools={tools} version={version} onMade={bump} />}
    </div>
  );
}
