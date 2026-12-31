// What the workspace's screens share: button styles, and a job followed to its end.

import { ApiError, FINISHED, JobUnknown, tool } from "./api";

type Job = { job_id: string; state: string; waiting_for?: string; result?: unknown; error_code?: string };

export const button = "rounded-lg border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
export const primary = "rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50";
export const field = "rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900";

export const stateWord = (state: string): string => (state === "model_start" ? "Starting the model" : state);

export const RETRYING = "Connection problem, trying again";
const POLL_MS = 1500;
const LONGEST_WAIT_MS = 30_000;
/** How long a job is asked about without one answer before the page gives up on it. */
export const GIVE_UP_MS = 10 * 60_000;

/** Whether asking again can help: no connection, a time-out, too many requests or a server error. */
export function temporary(e: unknown): boolean {
  return e instanceof ApiError && (e.status === 0 || e.status === 408 || e.status === 429 || e.status >= 500);
}

/** Milliseconds before asking again after ``failures`` failed answers in a row. */
export function pause(failures: number, usual: number): number {
  return Math.min(LONGEST_WAIT_MS, usual * 2 ** failures);
}

const after = (ms: number) => new Promise((go) => window.setTimeout(go, ms));

/** Ask about a job that has started until there is an answer: a temporary failure is tried again,
 * more and more slowly; a refusal, or ten minutes without any answer, ends it. */
async function patiently(name: "get_job_status" | "get_job_result", id: string, onTrouble: () => void): Promise<Job> {
  const finished = name === "get_job_result"; // asked for only once the job has succeeded
  const began = Date.now();
  for (let failures = 1; ; failures += 1) {
    try {
      return await tool<Job>(name, { job_id: id }, { background: true });
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      if (!temporary(e)) throw !finished && [401, 403, 404].includes(e.status) ? new JobUnknown(e.status, e.code) : e;
      if (Date.now() - began > GIVE_UP_MS) throw new JobUnknown(e.status, e.code, finished);
      onTrouble();
      await after(pause(failures, POLL_MS));
    }
  }
}

const asked = new Map<string, Promise<unknown>>();

/** A read that several cards of one screen want when it opens or changes: asked once for all that ask
 * in the same moment. Never shared any longer, so nobody sees a list from before a change. */
export function shared<T>(name: string, args: Record<string, unknown> = {}): Promise<T> {
  const key = JSON.stringify([name, args]);
  const running = asked.get(key);
  if (running) return running as Promise<T>;
  const answer = tool<T>(name, args);
  asked.set(key, answer);
  queueMicrotask(() => asked.delete(key));
  return answer;
}

/** Start a job tool and follow it to the end; ``onState`` sees each state and the job's id. */
export async function runJob<T>(name: string, args: Record<string, unknown>, onState: (state: string, job: string) => void): Promise<T> {
  let job: Job;
  try {
    job = await tool<Job>(name, { ...args, wait_seconds: 0 });
  } catch (e) {
    // The request may have arrived although its reply did not: never start it twice.
    throw e instanceof ApiError && [0, 502, 504].includes(e.status) ? new JobUnknown(e.status, e.code) : e;
  }
  return follow<T>(job, onState);
}

/** Follow a job that has started, by whatever screen, to its end and return its result. */
export async function follow<T>(started: Job, onState: (state: string, job: string) => void): Promise<T> {
  let job = started;
  const id = job.job_id;
  const trouble = () => onState(RETRYING, id);
  onState(job.state, id);
  while (!FINISHED.has(job.state)) {
    await after(POLL_MS);
    job = await patiently("get_job_status", id, trouble);
    onState(job.waiting_for ?? job.state, id);
  }
  if (job.state !== "succeeded") throw new ApiError(409, job.error_code ?? job.state);
  return (await patiently("get_job_result", id, trouble)).result as T;
}
