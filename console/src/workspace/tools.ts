// What the workspace's screens share: button styles, and a job followed to its end.

import { ApiError, FINISHED, tool } from "./api";

type Job = { job_id: string; state: string; waiting_for?: string; result?: unknown; error_code?: string };

export const button = "rounded-lg border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
export const primary = "rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50";
export const field = "rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900";

export const stateWord = (state: string): string => (state === "model_start" ? "Starting the model" : state);

/** Start a job tool and follow it to the end; ``onState`` sees each state. */
export async function runJob<T>(name: string, args: Record<string, unknown>, onState: (s: string) => void): Promise<T> {
  let job = await tool<Job>(name, { ...args, wait_seconds: 0 });
  onState(job.state);
  while (!FINISHED.has(job.state)) {
    await new Promise((r) => window.setTimeout(r, 1500));
    job = await tool<Job>("get_job_status", { job_id: job.job_id });
    onState(job.waiting_for ?? job.state);
  }
  if (job.state !== "succeeded") throw new ApiError(409, job.error_code ?? job.state);
  const done = await tool<Job>("get_job_result", { job_id: job.job_id });
  return done.result as T;
}
