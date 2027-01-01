// Live sessions (W5, ADR-0044): a person starts, changes and stops their own live vision sessions
// here, each one gateway call through the workspace's relay. The camera itself only ever opens in
// the managed viewer (ADR-0024): this page has no camera, and its Permissions-Policy denies it.
// (Its microphone belongs to voice sessions in Chat: voice.tsx, ADR-0050.) A session ends at its lifetime, on Stop, when the grant ends or
// is revoked, or on the owner's emergency stop.

import { useCallback, useEffect, useState } from "react";
import type { ReactNode } from "react";

import { FINISHED, describe, tool, type MyJob } from "./api";
import { Structured } from "./data";
import { clock, useCountdown } from "../countdown";

export { clock, useCountdown };

export type LiveState = {
  session_id: string;
  state: string;
  focus?: string;
  interval_seconds?: number;
  seconds_left?: number | null;
  frames_received?: number;
  frames_processed?: number;
  frames_skipped?: number;
  observations: { seq: number; [key: string]: unknown }[];
};

const VIEWER = "/viewer/#vision";
const button = "rounded-lg border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
const primary = "rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50";
const field = "rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900";

/** The person's running live sessions, from the shell's job list. */
export function liveSessions(jobs: MyJob[] | null): MyJob[] {
  return (jobs ?? []).filter((j) => j.tool === "start_vision_session" && !FINISHED.has(j.state));
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Start({ onStarted }: { onStarted: () => void }) {
  const [focus, setFocus] = useState("");
  const [every, setEvery] = useState(2);
  const [minutes, setMinutes] = useState(5);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const start = () => {
    setBusy(true);
    setMessage(null);
    tool<{ session_id: string }>("start_vision_session", { focus: focus.trim(), interval_seconds: every, minutes }).then(
      () => { setFocus(""); setMessage("Started. Open the camera to send it frames."); onStarted(); },
      (e: unknown) => setMessage(describe(e)),
    ).finally(() => setBusy(false));
  };
  return (
    <Card title="Start a live camera session">
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
        The local vision model describes what your camera sees. Frames go only to this Spark, are held in memory until the model has
        seen them and are never stored. The camera opens in the managed viewer, only when you press Start camera there.
      </p>
      <div className="grid gap-3 sm:grid-cols-2 sm:items-end lg:grid-cols-[1fr_auto_auto_auto]">
        <label className="grid gap-1 text-sm">
          <span>Question (optional)</span>
          <input aria-label="Question" value={focus} maxLength={300} onChange={(e) => setFocus(e.target.value)} placeholder="For example: is the door open?" className={field} />
        </label>
        <label className="grid gap-1 text-sm">
          <span>Every</span>
          <select aria-label="Frame interval" value={every} onChange={(e) => setEvery(Number(e.target.value))} className={field}>
            {[1, 2, 5, 10, 30].map((s) => <option key={s} value={s}>{s} s</option>)}
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          <span>Ends after</span>
          <select aria-label="Lifetime" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} className={field}>
            {[1, 2, 5, 10].map((m) => <option key={m} value={m}>{m} min</option>)}
          </select>
        </label>
        <button type="button" disabled={busy} onClick={start} className={primary}>Start session</button>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
    </Card>
  );
}

function Running({ job, onChanged }: { job: MyJob; onChanged: () => void }) {
  const [live, setLive] = useState<LiveState | null>(null);
  const [focus, setFocus] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const read = useCallback(() => {
    tool<LiveState>("get_vision_observations", { session_id: job.job_id }).then(
      (r) => { setLive(r); if (FINISHED.has(r.state)) onChanged(); },
      (e: unknown) => setMessage(describe(e)),
    );
  }, [job.job_id, onChanged]);
  useEffect(() => {
    read();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") read(); }, 3000);
    return () => window.clearInterval(t);
  }, [read]);
  const left = useCountdown(live?.seconds_left);
  const update = () => {
    tool("update_vision_session", { session_id: job.job_id, focus: focus.trim() }).then(
      () => { setFocus(""); setMessage("Question changed."); read(); },
      (e: unknown) => setMessage(describe(e)),
    );
  };
  const stop = () => tool("stop_vision_session", { session_id: job.job_id }).then(onChanged, (e: unknown) => setMessage(describe(e)));
  const latest = live?.observations.at(-1);
  return (
    <Card title="Live session">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="inline-flex items-center gap-1 rounded-full bg-rose-100 px-2 py-0.5 text-xs font-semibold text-rose-900 dark:bg-rose-900/50 dark:text-rose-100">
          <span aria-hidden="true">●</span> {live?.state === "queued" || live?.state === "retry_wait" ? "waiting to start (another session is running)" : left === null ? "starting (the model is loading)" : `${clock(left)} left`}
        </span>
        <span className="text-slate-600 dark:text-slate-300">{live?.focus ? <>Question: <q>{live.focus}</q></> : "Describing what the camera sees"}</span>
      </div>
      <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
        {live ? `${live.frames_received ?? 0} frames received, ${live.frames_processed ?? 0} seen by the model, ${live.frames_skipped ?? 0} skipped while it was busy.` : "Loading…"}
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <a href={VIEWER} target="_blank" rel="noopener" className={primary}>Open camera</a>
        <button type="button" onClick={stop} className="rounded-xl border border-rose-300 px-4 py-2 text-sm text-rose-800 dark:border-rose-800 dark:text-rose-200">Stop session</button>
      </div>
      <div className="mt-3 flex gap-2">
        <input aria-label="New question" value={focus} maxLength={300} onChange={(e) => setFocus(e.target.value)} placeholder="Change the question" className={`min-w-0 flex-1 ${field}`} />
        <button type="button" onClick={update} disabled={!focus.trim()} className={button}>Change</button>
      </div>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      <div className="mt-3" aria-label="Latest observation" aria-live="polite">
        {latest ? <Structured value={latest} /> : <p className="text-sm text-slate-500">No observation yet.</p>}
      </div>
    </Card>
  );
}

export function Live({ jobs, refreshJobs }: { jobs: MyJob[] | null; refreshJobs: () => void }) {
  const running = liveSessions(jobs);
  return (
    <div className="space-y-4">
      {running.map((j) => <Running key={j.job_id} job={j} onChanged={refreshJobs} />)}
      {jobs !== null && running.length === 0 && <Start onStarted={refreshJobs} />}
      {jobs === null && <p>Loading…</p>}
      <Card title="When a session ends">
        <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
          <li>At the time you chose (at most 10 minutes), or when you press Stop here, in the viewer or from your assistant.</li>
          <li>When your access ends or is withdrawn, checked every few seconds, or when the owner stops all work.</li>
          <li>The viewer turns the camera off when you leave its page or lock your phone; the session keeps its time until it ends.</li>
          <li>A camera session never uses your microphone. That opens only in Chat, in a voice session, while you talk.</li>
        </ul>
      </Card>
    </div>
  );
}
