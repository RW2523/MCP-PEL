// Recorded video (ADR-0051): look at one of your own videos, or make a private part of it. The video
// itself plays only in the managed viewer; here a person sees times and the model's words.

import { useState } from "react";
import type { ReactNode } from "react";

import { describe } from "./api";
import { button, field, runJob } from "./tools";

type Moment = { at_seconds: number; description: string };
export type VideoFound = {
  duration_seconds: number; width: number; height: number; moments: Moment[]; unread_moments: number;
  summary: string | null; has_sound: boolean; words: string | null; words_truncated: boolean;
};
type Part = { duration_seconds: number | null; operation: string; truncated: boolean };

/** "1:05.5" for 65.5 seconds. */
export function clock(seconds: number): string {
  const tenths = Math.round(seconds * 10);
  const whole = Math.floor(tenths / 10);
  const rest = tenths % 10;
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}${rest ? `.${rest}` : ""}`;
}

/** Milliseconds from "65", "65.5" or "1:05"; null when it is not a time. */
export function milliseconds(text: string): number | null {
  const found = /^(?:(\d{1,2}):)?(\d{1,3}(?:[.,]\d{1,3})?)$/.exec(text.trim());
  if (!found) return null;
  const seconds = Number((found[2] ?? "").replace(",", "."));
  if (found[1] !== undefined && seconds >= 60) return null;
  return Math.round((Number(found[1] ?? 0) * 60 + seconds) * 1000);
}

export function VideoTools({ id, analyze, onMade }: { id: string; analyze: boolean; onMade: () => void }) {
  const [question, setQuestion] = useState("");
  const [operation, setOperation] = useState("cut");
  const [from, setFrom] = useState("0:00");
  const [to, setTo] = useState("");
  const [state, setState] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [found, setFound] = useState<VideoFound | null>(null);

  const look = () => {
    setMessage(null);
    setState("queued");
    runJob<VideoFound>("analyze_video", { artifact_id: id, ...(question.trim() ? { question: question.trim() } : {}) }, setState)
      .then(setFound, (e: unknown) => setMessage(describe(e))).finally(() => setState(null));
  };
  const make = () => {
    const start = milliseconds(from);
    const end = to.trim() ? milliseconds(to) : undefined;
    if (start === null || end === null || (end !== undefined && operation !== "picture" && end <= start)) {
      setMessage("Write times like 1:05 or 65, with the end after the start.");
      return;
    }
    setMessage(null);
    setState("queued");
    runJob<Part>("process_video", {
      artifact_id: id, operation, start_ms: start, ...(end !== undefined && operation !== "picture" ? { end_ms: end } : {}),
    }, setState).then(
      (r) => { setMessage(`Saved as a new private file${r.duration_seconds === null ? "" : ` (${clock(r.duration_seconds)})`}${r.truncated ? ", shortened to the longest sound a file may hold" : ""}.`); onMade(); },
      (e: unknown) => setMessage(describe(e)),
    ).finally(() => setState(null));
  };
  const row = (children: ReactNode) => <div className="flex flex-wrap items-center gap-2">{children}</div>;

  return (
    <div role="group" aria-label="Video" className="mt-2 w-full space-y-2 rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700">
      {analyze && row(<>
        <input aria-label="Question about the video" placeholder="Question (optional)" maxLength={300} value={question} onChange={(e) => setQuestion(e.target.value)} className={`${field} min-w-0 flex-1`} />
        <button type="button" className={button} disabled={state !== null} onClick={look}>Look at it</button>
      </>)}
      {row(<>
        <select aria-label="Make" value={operation} onChange={(e) => setOperation(e.target.value)} className={field}>
          <option value="cut">Cut a part (up to 2 minutes)</option>
          <option value="picture">Take a picture</option>
          <option value="sound">Take the sound</option>
        </select>
        <label>{operation === "picture" ? "At" : "From"} <input aria-label="From" value={from} onChange={(e) => setFrom(e.target.value)} className={`${field} w-20`} /></label>
        {operation !== "picture" && <label>to <input aria-label="To" placeholder="end" value={to} onChange={(e) => setTo(e.target.value)} className={`${field} w-20`} /></label>}
        <button type="button" className={button} disabled={state !== null} onClick={make}>Save as new file</button>
      </>)}
      {state && <p role="status">{state === "model_start" ? "Starting the model" : state}…</p>}
      {message && <p role="status">{message}</p>}
      {found && (
        <div>
          <p className="text-xs">A local model looked at {found.moments.length} pictures from this video. It can be wrong, and it did not see what happens between them.</p>
          {found.summary && <p className="mt-1 whitespace-pre-line">{found.summary}</p>}
          <ul aria-label="Moments" className="mt-1 space-y-1">
            {found.moments.map((m, i) => <li key={i}><span className="text-slate-500">{clock(m.at_seconds)}</span> {m.description}</li>)}
          </ul>
          {found.unread_moments > 0 && <p className="mt-1 text-xs">Pictures the model could not describe: {found.unread_moments}.</p>}
          {found.words && <p className="mt-1"><span className="text-slate-500">Words heard:</span> {found.words}{found.words_truncated ? " …" : ""}</p>}
          {found.has_sound && !found.words && <p className="mt-1 text-xs">No words were written down from its sound.</p>}
        </div>
      )}
    </div>
  );
}
