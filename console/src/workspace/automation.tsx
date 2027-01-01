// Automation (W4, ADR-0039): a person's agents and the coder, reviewed workflows with previews,
// browser tasks (ADR-0048), schedules, their job history, the approvals they wait for, and recent updates. Every action is
// one tool call through the workspace's relay, so the gateway decides it under the same policies
// as an MCP host. Approvals are decided by the owner (pelctl or the console), never here; raw
// diffs and files open in the managed viewer.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";

import { ApiError, FINISHED, JobUnknown, describe, tool, type Asked, type MyJob } from "./api";
import { Structured } from "./data";
import { Tabs } from "./tabs";
import { GIVE_UP_MS, RETRYING, button, field, pause, primary, runJob, stateWord, temporary } from "./tools";

type Agent = { profile: string; description: string; tools: string[]; max_turns: number; max_seconds: number; digest: string };
type Workflow = { workflow: string; description: string; inputs: string[]; digest: string };
type Problem = { code: string; node: string | null; input: string | null };
type Step = {
  node: string; tool: string; permitted: boolean | null /* null: a built-in step, not a tool */; needs_approval: boolean; fallback: string | null;
  application: "none" | "ready" | "cold" | "unavailable" | "unknown";
};
type Validation = { workflow: string; valid: boolean; problems: Problem[]; steps: Step[]; approval: string };
type Schedule = { schedule_id: string; capability: string; every_minutes: number | null; daily_at: string | null; timezone: string; max_runs: number; runs: number; status: string; ended_reason: string | null; next_run_at: string | null };
type Approval = { approval_id: string; kind: string; subject: string | null; state: string; requested_at: string; expires_at: string; decided_at: string | null; uses: number; max_uses: number };
type Access = { request_id: string; purpose: string; minutes: number; status: string; requested_at: string; expires_at: string; decided_at: string | null; grant_id: string | null };
type Job = { job_id: string; state: string; result?: unknown; error_code?: string };
type Change = { change_id: string; base_commit: string; diff_sha256: string; artifact_id: string; files: number; added: number; removed: number };
type Target = { target: string; display_name: string; description: string; simulated: boolean; sites: string[]; allowed: string[]; needs_approval: string[]; max_steps: number; max_minutes: number };
type BrowserAction = { n: number; action: string; effect: string; outcome: string };
type ComputerSession = {
  session_id: string; state: string; error_code: string | null;
  progress: { target: string; simulated: boolean; step: number; max_steps: number; seconds_left: number | null; waiting: { approval_id: string; effect: string; seconds: number } | null; actions: BrowserAction[]; screenshots: string[] } | null;
  result: { target: string; simulated: boolean; ended: string; answer: string | null; grounded: boolean; label: string; steps: number; actions: BrowserAction[]; screenshots: string[] } | null;
};
type TestRun = { step: string; outcome: string; tests_run: number; failures: number; errors: number; output: string | null; cut: boolean; removed: number };
type AgentResult = {
  profile: string; answer: string | null; stopped: string; turns: number; repository?: string | null;
  change_status?: string | null; change?: Change | null; tests?: { runs: number; shown: TestRun[] }; steps: { id: string; tool: string; outcome: string; label: string | null }[];
};

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5 dark:border-slate-800 dark:bg-slate-900">
      <h2 className="mb-3 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Pill({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "green" | "amber" | "red" }) {
  const tones = {
    slate: "bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-200",
    green: "bg-emerald-100 text-emerald-900 dark:bg-emerald-900/50 dark:text-emerald-200",
    amber: "bg-amber-100 text-amber-900 dark:bg-amber-900/50 dark:text-amber-200",
    red: "bg-rose-100 text-rose-900 dark:bg-rose-900/50 dark:text-rose-200",
  };
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${tones[tone]}`}>{children}</span>;
}

function toneOf(state: string): "slate" | "green" | "amber" | "red" {
  if (state === "succeeded" || state === "approved" || state === "active" || state === "used") return "green";
  if (state === "failed" || state === "denied" || state === "timed_out") return "red";
  if (state === "pending" || state === "running" || state === "queued" || state === "retry_wait") return "amber";
  return "slate";
}

function when(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
}

const short = (id: string) => `${id.slice(0, 8)}…${id.slice(-4)}`;

// --- agents and the coder ------------------------------------------------------------------

/** Show the error, and refresh the approval list at once when an action now waits for one. */
function failed(setMessage: (m: string) => void, onApproval: () => void) {
  return (e: unknown) => {
    setMessage(describe(e));
    if (e instanceof ApiError && e.code === "approval_required") onApproval();
  };
}

/** What the coder's test runs printed: the end of each, with secrets, addresses and paths already
 * taken out on the Spark (ADR-0057). Shown as plain text; tests can print anything. */
function TestRuns({ tests }: { tests: { runs: number; shown: TestRun[] } }) {
  return (
    <div role="group" aria-label="Test runs" className="space-y-2 rounded-xl border border-slate-200 p-3 text-xs dark:border-slate-700">
      <p className="text-sm font-medium">Test runs{tests.runs > tests.shown.length ? `: the last ${tests.shown.length} of ${tests.runs}` : ""}</p>
      {tests.shown.map((t, i) => (
        <details key={i} open={i === tests.shown.length - 1}>
          <summary className="cursor-pointer">{t.step}: <Pill tone={t.outcome === "passed" ? "green" : "red"}>{t.outcome.replaceAll("_", " ")}</Pill> {t.tests_run} tests, {t.failures} failed, {t.errors} errors</summary>
          {t.output === null ? <p className="mt-1">The output is not shown: its label does not allow it here.</p> : (
            <>
              <pre className="mt-1 max-h-64 overflow-auto rounded-lg bg-slate-100 p-2 dark:bg-slate-950">{t.output || "(nothing printed)"}</pre>
              <p className="text-slate-500">{t.cut ? "Only the end is shown. " : ""}{t.removed > 0 ? `${t.removed} part(s) that looked private were taken out.` : ""}</p>
            </>
          )}
        </details>
      ))}
    </div>
  );
}

function Agents({ tools, onApproval }: { tools: Set<string>; onApproval: () => void }) {
  const [agents, setAgents] = useState<Agent[] | null>(null);
  const [profile, setProfile] = useState("");
  const [goal, setGoal] = useState("");
  const [repository, setRepository] = useState("");
  const [state, setState] = useState<string | null>(null);
  const [job, setJob] = useState<string | null>(null);
  const [result, setResult] = useState<AgentResult | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    tool<{ agents: Agent[] }>("list_agents").then(
      (r) => { setAgents(r.agents); setProfile((p) => p || r.agents[0]?.profile || ""); },
      (e: unknown) => setMessage(describe(e)),
    );
  }, []);
  const chosen = agents?.find((a) => a.profile === profile);
  const coding = chosen?.tools.includes("run_tests") ?? false;
  const go = () => {
    if (!goal.trim() || !profile) return;
    setResult(null); setMessage(null); setState("queued");
    const args: Record<string, unknown> = { profile, goal: goal.trim() };
    if (coding && repository.trim()) args.repository = repository.trim();
    runJob<AgentResult>("run_agent", args, (s, id) => { setState(s); setJob(id); })
      .then(setResult, (e: unknown) => setMessage(describe(e)))
      .finally(() => { setState(null); setJob(null); });
  };
  const stop = () => { if (job) tool("cancel_job", { job_id: job }).catch((e: unknown) => setMessage(describe(e))); };
  const apply = (change: Change) => {
    setMessage(null);
    runJob<{ branch: string; commit: string }>("apply_code_change", { change_id: change.change_id }, () => undefined).then(
      (r) => setMessage(`Applied as the local branch ${r.branch} (commit ${r.commit.slice(0, 12)}). Nothing was pushed.`),
      failed(setMessage, onApproval),
    );
  };
  if (agents === null) return <Card title="Agents">{message ? <p role="alert" className="text-sm">{message}</p> : <p className="text-sm">Loading…</p>}</Card>;
  return (
    <Card title="Agents">
      {agents.length === 0 ? <p className="text-sm text-slate-500">No agent is available to you.</p> : (
        <>
          <div className="grid gap-2 sm:grid-cols-2">
            <select aria-label="Agent" value={profile} onChange={(e) => setProfile(e.target.value)} className={field}>
              {agents.map((a) => <option key={a.profile} value={a.profile}>{a.profile}</option>)}
            </select>
            {coding && (
              <input aria-label="Repository" value={repository} maxLength={41} onChange={(e) => setRepository(e.target.value)}
                placeholder="A repository the owner registered for you" className={field} />
            )}
            <textarea aria-label="Goal" value={goal} maxLength={2000} rows={3} onChange={(e) => setGoal(e.target.value)}
              placeholder={coding ? "For example: fix the failing unit test in the parser" : "Describe what the agent should do"} className={`${field} sm:col-span-2`} />
          </div>
          {chosen && <p className="mt-2 text-xs text-slate-500">{chosen.description} Tools: {chosen.tools.join(", ")}. At most {chosen.max_turns} turns, {Math.round(chosen.max_seconds / 60)} minutes.</p>}
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button type="button" className={primary} onClick={go} disabled={state !== null}>{state ? `${stateWord(state)}…` : "Run agent"}</button>
            {state !== null && <button type="button" className={button} onClick={stop} disabled={!job}>Stop</button>}
          </div>
        </>
      )}
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {result && (
        <div className="mt-3 space-y-2" aria-label="Agent result">
          {result.answer && <p className="text-sm">{result.answer}</p>}
          <p className="flex flex-wrap gap-1 text-xs"><Pill>{result.stopped.replaceAll("_", " ")}</Pill><Pill>{result.turns} turns</Pill>{result.repository && <Pill>{result.repository}</Pill>}</p>
          {result.steps.length > 0 && (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead><tr><th className="py-1 pr-2">Step</th><th className="pr-2">Tool</th><th>Outcome</th></tr></thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {result.steps.map((s) => (
                    <tr key={s.id}><td className="py-1 pr-2">{s.id}</td><td className="pr-2">{s.tool}</td>
                      <td><Pill tone={s.outcome === "succeeded" || s.outcome === "passed" ? "green" : s.outcome.toLowerCase().includes("fail") ? "red" : "slate"}>{s.outcome.replaceAll("_", " ")}</Pill></td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {result.tests && result.tests.runs > 0 && <TestRuns tests={result.tests} />}
          {result.change && (
            <div className="rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700">
              <p className="font-medium">Proposed change: {result.change.files} files, +{result.change.added} −{result.change.removed}</p>
              <p className="text-xs text-slate-500">Diff {result.change.diff_sha256.slice(0, 12)} on {result.change.base_commit.slice(0, 12)}. <a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">Read the diff in the managed viewer</a> ({short(result.change.artifact_id)}).</p>
              {tools.has("apply_code_change") && (
                <button type="button" className={`${button} mt-2`} onClick={() => apply(result.change as Change)}>Apply as a local branch (needs the owner's approval)</button>
              )}
            </div>
          )}
          {result.change_status && result.change_status !== "proposed" && <p className="text-xs text-slate-500">Change: {result.change_status.replaceAll("_", " ")}.</p>}
        </div>
      )}
    </Card>
  );
}

// --- computer automation (ADR-0048) ----------------------------------------------------------

const words = (list: string[]) => list.map((w) => w.replaceAll("_", " ")).join(", ");

/** One browser task on a reviewed target. It shows the approvals the session waits for and never
 * decides one; screenshots open in the managed viewer only. */
function BrowserTasks({ jobs, onApproval }: { jobs: MyJob[] | null; onApproval: () => void }) {
  const [targets, setTargets] = useState<Target[] | null>(null);
  const [chosen, setChosen] = useState("");
  const [task, setTask] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [session, setSession] = useState<ComputerSession | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    tool<{ targets: Target[] }>("list_automation_targets").then(
      (r) => { setTargets(r.targets); setChosen((c) => c || r.targets[0]?.target || ""); },
      (e: unknown) => setMessage(describe(e)),
    );
  }, []);
  // A session that is still running (started here earlier, or on another screen) is picked up.
  const running = (jobs ?? []).find((j) => j.tool === "execute_browser_task" && !FINISHED.has(j.state))?.job_id;
  useEffect(() => { if (running) setOpen((o) => o ?? running); }, [running]);
  const waiting = session?.progress?.waiting?.approval_id;
  useEffect(() => { if (waiting) onApproval(); }, [waiting, onApproval]);
  useEffect(() => {
    if (open === null) return;
    let live = true;
    let timer = 0;
    let failures = 0;
    let answered = Date.now();
    const look = () => {
      tool<ComputerSession>("get_computer_session", { session_id: open }, { background: true }).then(
        (s) => {
          if (!live) return;
          if (failures > 0) setMessage(null);
          failures = 0;
          answered = Date.now();
          setSession(s);
          if (!FINISHED.has(s.state)) timer = window.setTimeout(look, 2000);
        },
        (e: unknown) => {
          if (!live) return;
          // A lost answer is not a lost session: what is shown stays, and the page asks again.
          if (temporary(e) && Date.now() - answered < GIVE_UP_MS) {
            failures += 1;
            setMessage(`${RETRYING}. The session goes on by itself.`);
            timer = window.setTimeout(look, pause(failures, 2000));
            return;
          }
          setSession(null);
          setMessage(describe(e instanceof ApiError ? new JobUnknown(e.status, e.code) : e));
        },
      );
    };
    look();
    return () => { live = false; window.clearTimeout(timer); };
  }, [open]);
  const target = targets?.find((t) => t.target === chosen);
  const busy = session !== null && !FINISHED.has(session.state);
  const start = () => {
    if (!task.trim() || !chosen) return;
    setMessage(null);
    tool<{ session_id: string }>("execute_browser_task", { target: chosen, task: task.trim() }).then(
      (r) => { setSession(null); setOpen(r.session_id); },
      failed(setMessage, onApproval),
    );
  };
  const stop = () => { if (open) tool("stop_computer_session", { session_id: open }).then(() => setMessage("Stopping."), (e: unknown) => setMessage(describe(e))); };
  const shown = session?.result ?? session?.progress ?? null;
  return (
    <Card title="Browser tasks">
      {targets === null ? <p className="text-sm">{message ?? "Loading…"}</p> : targets.length === 0 ? <p className="text-sm text-slate-500">No target is registered.</p> : (
        <>
          <div className="grid gap-2">
            <select aria-label="Target" value={chosen} onChange={(e) => setChosen(e.target.value)} className={field}>
              {targets.map((t) => <option key={t.target} value={t.target}>{t.display_name}</option>)}
            </select>
            <textarea aria-label="Browser task" value={task} maxLength={1000} rows={2} onChange={(e) => setTask(e.target.value)}
              placeholder="For example: read the meal policy" className={field} />
          </div>
          {target && (
            <div className="mt-2 space-y-1 text-xs text-slate-500">
              {target.simulated && <p><Pill tone="amber">simulated</Pill> A made-up web site for testing. No real computer or browser is controlled.</p>}
              <p>{target.description}</p>
              <p>Sites: {target.sites.join(", ")}. Without asking: {words(target.allowed)}. Each time with the owner's approval: {words(target.needs_approval) || "nothing"}. Everything else is refused. At most {target.max_steps} steps, {target.max_minutes} minutes.</p>
            </div>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button type="button" className={primary} onClick={start} disabled={busy}>Start browser task</button>
            {busy && <button type="button" className={button} onClick={stop}>Stop session</button>}
          </div>
        </>
      )}
      {message && targets !== null && <p role="status" className="mt-2 text-sm">{message}</p>}
      {session && (
        <div className="mt-3 space-y-2 rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700" aria-label="Browser session">
          <p className="flex flex-wrap gap-1 text-xs">
            <Pill tone={toneOf(session.state)}>{session.state.replaceAll("_", " ")}</Pill>
            {shown?.simulated && <Pill tone="amber">simulated</Pill>}
            {shown && <Pill>{shown.target}</Pill>}
            {session.progress && <Pill>step {session.progress.step} of {session.progress.max_steps}</Pill>}
            {session.progress?.seconds_left != null && <Pill>{Math.ceil(session.progress.seconds_left / 60)} min left</Pill>}
            {session.result && <Pill>{session.result.ended.replaceAll("_", " ")}</Pill>}
          </p>
          {session.progress?.waiting && (
            <p role="status"><Pill tone="amber">waiting for the owner</Pill> The next action ({session.progress.waiting.effect.replaceAll("_", " ")}) needs approval {session.progress.waiting.approval_id}. The owner decides it with pelctl or the console, not here.</p>
          )}
          {session.error_code && <p>Stopped: {session.error_code.replaceAll("_", " ")}.</p>}
          {session.result?.answer && <p>{session.result.answer}</p>}
          {session.result && !session.result.grounded && session.result.ended === "finished" && <p>The answer was withheld: it has a number that is not on any page the session read.</p>}
          {shown && shown.actions.length > 0 && (
            <ol className="space-y-1 text-xs" aria-label="Actions">
              {shown.actions.map((a, i) => (
                <li key={i}>{a.n}. {a.action} ({a.effect.replaceAll("_", " ")}) <Pill tone={a.outcome === "done" ? "green" : "red"}>{a.outcome.replaceAll("_", " ")}</Pill></li>
              ))}
            </ol>
          )}
          {shown && shown.screenshots.length > 0 && (
            <p className="text-xs">{shown.screenshots.length} {shown.screenshots.length === 1 ? "screenshot" : "screenshots"}, kept for an hour: <a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">open in the managed viewer</a> ({shown.screenshots.map(short).join(", ")}).</p>
          )}
        </div>
      )}
    </Card>
  );
}

// --- workflows and schedules ---------------------------------------------------------------

const OUTLOOK: Partial<Record<Step["application"], string>> = {
  cold: "its model starts first", unavailable: "its model cannot run now",
};

/** The steps of a previewed workflow, and which of them would only stand in for another. */
function Steps({ steps }: { steps: Step[] }) {
  if (steps.length === 0) return null;
  const toolOf = (node: string) => steps.find((s) => s.node === node)?.tool ?? node;
  const instead = new Map(steps.filter((s) => s.fallback !== null).map((s) => [s.fallback as string, s.node]));
  return (
    <ol aria-label="Steps" className="mt-2 list-decimal space-y-1 pl-5 text-xs">
      {steps.map((s) => (
        <li key={s.node}>
          <code>{s.tool}</code> <span className="text-slate-500">({s.node.replaceAll("_", " ")})</span>{" "}
          {s.permitted === true && <Pill tone="green">you may use it</Pill>}
          {s.permitted === false && <Pill tone="red">not permitted</Pill>}
          {s.permitted === null && <Pill>built in, no tool needed</Pill>}{" "}
          {s.needs_approval && <><Pill tone="amber">needs the owner's approval</Pill>{" "}</>}
          {OUTLOOK[s.application] && <><Pill tone={s.application === "unavailable" ? "red" : "slate"}>{OUTLOOK[s.application]}</Pill>{" "}</>}
          {s.fallback !== null && <span>If it cannot run: <code>{toolOf(s.fallback)}</code>. </span>}
          {instead.has(s.node) && <span>Runs only in place of <code>{toolOf(instead.get(s.node) as string)}</code>.</span>}
        </li>
      ))}
    </ol>
  );
}

function Workflows({ tools, onScheduled, onApproval }: { tools: Set<string>; onScheduled: () => void; onApproval: () => void }) {
  const [workflows, setWorkflows] = useState<Workflow[] | null>(null);
  const [chosen, setChosen] = useState("");
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [check, setCheck] = useState<Validation | null>(null);
  const [state, setState] = useState<string | null>(null);
  const [result, setResult] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [dailyAt, setDailyAt] = useState("08:00");
  useEffect(() => {
    tool<{ workflows: Workflow[] }>("list_workflows").then(
      (r) => { setWorkflows(r.workflows); setChosen((c) => c || r.workflows[0]?.workflow || ""); },
      (e: unknown) => setMessage(describe(e)),
    );
  }, []);
  const workflow = workflows?.find((w) => w.workflow === chosen);
  useEffect(() => { setInputs({}); setCheck(null); setResult(null); }, [chosen]);
  const values = useMemo(() => Object.fromEntries(Object.entries(inputs).filter(([, v]) => v.trim() !== "")), [inputs]);
  const preview = () => tool<Validation>("validate_workflow", { workflow: chosen, inputs: values }).then(setCheck, (e: unknown) => setMessage(describe(e)));
  const run = () => {
    setResult(null); setMessage(null); setState("queued");
    runJob<unknown>("run_workflow", { workflow: chosen, inputs: values }, setState)
      .then(setResult, failed(setMessage, onApproval))
      .finally(() => setState(null));
  };
  const schedule = () => {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    tool("schedule_task", { capability: "run_workflow", arguments: { workflow: chosen, inputs: values }, daily_at: dailyAt, timezone: zone, max_runs: 30 })
      .then(() => { setMessage(`Scheduled daily at ${dailyAt} (${zone}).`); onScheduled(); }, (e: unknown) => setMessage(describe(e)));
  };
  if (workflows === null) return <Card title="Workflows">{message ? <p role="alert" className="text-sm">{message}</p> : <p className="text-sm">Loading…</p>}</Card>;
  return (
    <Card title="Workflows">
      {workflows.length === 0 ? <p className="text-sm text-slate-500">No reviewed workflow is available to you.</p> : (
        <>
          <select aria-label="Workflow" value={chosen} onChange={(e) => setChosen(e.target.value)} className={field}>
            {workflows.map((w) => <option key={w.workflow} value={w.workflow}>{w.workflow.replaceAll("_", " ")}</option>)}
          </select>
          {workflow && <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{workflow.description}</p>}
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            {workflow?.inputs.map((name) => (
              <label key={name} className="text-sm">
                <span className="mb-1 block text-xs text-slate-500">{name.replaceAll("_", " ")}</span>
                <input aria-label={name} value={inputs[name] ?? ""} maxLength={500} onChange={(e) => setInputs({ ...inputs, [name]: e.target.value })} className={`${field} w-full`} />
              </label>
            ))}
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <button type="button" className={button} onClick={preview}>Preview</button>
            <button type="button" className={primary} onClick={run} disabled={state !== null}>{state ? `${stateWord(state)}…` : "Run workflow"}</button>
            {tools.has("schedule_task") && (
              <>
                <input aria-label="Daily at" type="time" value={dailyAt} onChange={(e) => setDailyAt(e.target.value)} className={field} />
                <button type="button" className={button} onClick={schedule}>Schedule daily</button>
              </>
            )}
          </div>
        </>
      )}
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      {check && (
        <div role="status" className="mt-3 rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700">
          <p>{check.valid ? "Ready to run." : "Not ready."} Approval: {check.approval.replaceAll("_", " ")}. Nothing has run.</p>
          {check.problems.length > 0 && <ul className="mt-1 list-disc pl-5 text-xs">{check.problems.map((p, i) => <li key={i}>{p.code.replaceAll("_", " ")}{p.input ? `: ${p.input}` : ""}{p.node ? ` (step ${p.node})` : ""}</li>)}</ul>}
          <Steps steps={check.steps} />
        </div>
      )}
      {result !== null && <div className="mt-3" aria-label="Workflow result"><Structured value={result} /></div>}
    </Card>
  );
}

function Schedules({ version }: { version: number }) {
  const [listed, setListed] = useState<Schedule[] | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => {
    tool<{ schedules: Schedule[] }>("list_schedules").then((r) => setListed(r.schedules), (e: unknown) => setMessage(describe(e)));
  }, []);
  useEffect(load, [load, version]);
  const cancel = (id: string) => tool("cancel_schedule", { schedule_id: id }).then(load, (e: unknown) => setMessage(describe(e)));
  return (
    <Card title="Schedules">
      {message && <p role="status" className="mb-2 text-sm">{message}</p>}
      {listed === null ? <p className="text-sm">Loading…</p> : listed.length === 0 ? <p className="text-sm text-slate-500">No schedule.</p> : (
        <ul className="divide-y divide-slate-100 dark:divide-slate-800">
          {listed.map((s) => (
            <li key={s.schedule_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <span>
                {s.capability.replaceAll("_", " ")} · {s.daily_at ? `daily at ${s.daily_at} (${s.timezone})` : `every ${s.every_minutes} min`} · {s.runs}/{s.max_runs} runs{" "}
                <Pill tone={toneOf(s.status)}>{s.status}</Pill>
                {s.next_run_at && <span className="text-xs text-slate-500"> next {when(s.next_run_at)}</span>}
              </span>
              {s.status === "active" && <button type="button" className={button} onClick={() => cancel(s.schedule_id)}>Cancel</button>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// --- history, approvals and updates --------------------------------------------------------

function History({ jobs, onChanged }: { jobs: MyJob[] | null; onChanged: () => void }) {
  const [which, setWhich] = useState<"all" | "active" | "finished">("all");
  const [opened, setOpened] = useState<{ id: string; result: unknown } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const shown = (jobs ?? []).filter((j) => which === "all" || (which === "active") !== FINISHED.has(j.state));
  const open = (id: string) => tool<Job>("get_job_result", { job_id: id }).then((r) => setOpened({ id, result: r.result }), (e: unknown) => setMessage(describe(e)));
  const cancel = (id: string) => tool("cancel_job", { job_id: id }).then(onChanged, (e: unknown) => setMessage(describe(e)));
  return (
    <Card title="Job history">
      <select aria-label="Which jobs" value={which} onChange={(e) => setWhich(e.target.value as "all" | "active" | "finished")} className={field}>
        <option value="all">All</option><option value="active">Running or waiting</option><option value="finished">Finished</option>
      </select>
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
      <ul className="mt-2 divide-y divide-slate-100 dark:divide-slate-800">
        {jobs === null && <li className="py-2 text-sm">Loading…</li>}
        {jobs !== null && shown.length === 0 && <li className="py-2 text-sm text-slate-500">No job.</li>}
        {shown.map((j) => (
          <li key={j.job_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
            <span><code className="text-xs">{j.tool}</code> <Pill tone={toneOf(j.state)}>{j.state.replaceAll("_", " ")}</Pill>{j.error_code && <span className="text-xs text-slate-500"> {j.error_code.replaceAll("_", " ")}</span>} <span className="text-xs text-slate-500">{when(j.created_at)}</span></span>
            <span className="flex gap-2">
              {j.state === "succeeded" && <button type="button" className={button} onClick={() => open(j.job_id)}>Result</button>}
              {!FINISHED.has(j.state) && <button type="button" className={button} onClick={() => cancel(j.job_id)}>Stop</button>}
            </span>
          </li>
        ))}
      </ul>
      {opened && <div className="mt-3 rounded-xl border border-slate-200 p-3 dark:border-slate-700" aria-label="Job result"><p className="mb-1 text-xs text-slate-500">{short(opened.id)}</p><Structured value={opened.result} /></div>}
    </Card>
  );
}

function Approvals({ approvals, access, tools, onChanged }: { approvals: Approval[] | null; access: Access[] | null; tools: Set<string>; onChanged: () => void }) {
  const [purpose, setPurpose] = useState("financial_reporting");
  const [minutes, setMinutes] = useState(60);
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const ask = () => {
    if (!reason.trim()) return;
    tool("request_access", { purpose, minutes, reason: reason.trim() }).then(() => { setReason(""); setMessage("Asked. The owner decides with pelctl."); onChanged(); }, (e: unknown) => setMessage(describe(e)));
  };
  return (
    <Card title="Approvals and access">
      <p className="mb-2 text-xs text-slate-500">The owner decides every request (pelctl or the console). This page only shows them; nothing here approves anything.</p>
      <ul className="divide-y divide-slate-100 dark:divide-slate-800">
        {(approvals ?? []).map((a) => (
          <li key={a.approval_id} className="py-2 text-sm">
            <Pill tone={toneOf(a.state)}>{a.state}</Pill> {a.kind.replaceAll("_", " ")}{a.subject ? `: ${a.subject.replaceAll("_", " ")}` : ""}
            <span className="text-xs text-slate-500"> · asked {when(a.requested_at)} · until {when(a.expires_at)}{a.max_uses > 1 ? ` · ${a.uses}/${a.max_uses} runs` : ""}</span>
          </li>
        ))}
        {(access ?? []).map((r) => (
          <li key={r.request_id} className="py-2 text-sm">
            <Pill tone={toneOf(r.status)}>{r.status}</Pill> access: {r.purpose.replaceAll("_", " ")} for {r.minutes} min
            <span className="text-xs text-slate-500"> · asked {when(r.requested_at)}</span>
          </li>
        ))}
        {approvals !== null && access !== null && approvals.length + access.length === 0 && <li className="py-2 text-sm text-slate-500">No request.</li>}
      </ul>
      {tools.has("request_access") && (
        <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-[auto_auto_minmax(0,1fr)_auto]">
          <select aria-label="Purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)} className={field}>
            <option value="financial_reporting">Financial reporting</option><option value="hr_case">HR case</option>
          </select>
          <select aria-label="Minutes" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} className={field}>
            {[30, 60, 240, 480].map((m) => <option key={m} value={m}>{m} minutes</option>)}
          </select>
          <input aria-label="Reason" value={reason} maxLength={300} onChange={(e) => setReason(e.target.value)} placeholder="Why you need it" className={`${field} min-w-0`} />
          <button type="button" className={button} onClick={ask}>Ask for access</button>
        </div>
      )}
      {message && <p role="status" className="mt-2 text-sm">{message}</p>}
    </Card>
  );
}

type Update = { key: string; text: string; tone: "green" | "red" | "amber" | "slate" };

/** What changed since this page last looked (kept in this page's memory only). */
function updatesBetween(before: Map<string, string> | null, jobs: MyJob[], approvals: Approval[], access: Access[]): Update[] {
  if (before === null) return [];
  const out: Update[] = [];
  for (const j of jobs) {
    const was = before.get(j.job_id);
    if (was !== undefined && was !== j.state && FINISHED.has(j.state)) out.push({ key: j.job_id, text: `${j.tool} ${j.state.replaceAll("_", " ")}`, tone: toneOf(j.state) });
  }
  for (const a of approvals) {
    const was = before.get(a.approval_id);
    if (was !== undefined && was !== a.state) out.push({ key: a.approval_id, text: `${a.kind.replaceAll("_", " ")} ${a.state}`, tone: toneOf(a.state) });
  }
  for (const r of access) {
    const was = before.get(r.request_id);
    if (was !== undefined && was !== r.status) out.push({ key: r.request_id, text: `access for ${r.purpose.replaceAll("_", " ")} ${r.status}`, tone: toneOf(r.status) });
  }
  return out;
}

export function Automation({ tools, jobs, refreshJobs }: { tools: Set<string>; jobs: MyJob[] | null; refreshJobs: () => void }) {
  const [approvals, setApprovals] = useState<Approval[] | null>(null);
  const [access, setAccess] = useState<Access[] | null>(null);
  const seen = useRef<Map<string, string> | null>(null);
  const [updates, setUpdates] = useState<Update[]>([]);
  const [version, setVersion] = useState(0);
  const load = useCallback((how: Asked) => {
    Promise.all([
      tools.has("list_my_approvals") ? tool<{ approvals: Approval[] }>("list_my_approvals", {}, how).then((r) => r.approvals) : Promise.resolve([] as Approval[]),
      tools.has("get_access_status") ? tool<{ requests: Access[] }>("get_access_status", {}, how).then((r) => r.requests) : Promise.resolve([] as Access[]),
    ]).then(([a, r]) => { setApprovals(a); setAccess(r); }, () => undefined);
  }, [tools]);
  // The page brings its lists up to date by itself; the action before it was the person's.
  const again = useCallback(() => load({ background: true }), [load]);
  const refresh = useCallback(() => { again(); refreshJobs(); }, [again, refreshJobs]);
  useEffect(() => {
    load({});
    const t = window.setInterval(() => { if (document.visibilityState === "visible") again(); }, 15_000);
    const back = () => { if (document.visibilityState === "visible") again(); };
    document.addEventListener("visibilitychange", back);
    return () => { window.clearInterval(t); document.removeEventListener("visibilitychange", back); };
  }, [load, again]);
  // What changed since this page last looked: the shell's job list plus the approvals asked here.
  useEffect(() => {
    if (jobs === null || approvals === null || access === null) return;
    const fresh = updatesBetween(seen.current, jobs, approvals, access);
    if (fresh.length) setUpdates((u) => [...fresh, ...u].slice(0, 20));
    seen.current = new Map<string, string>([
      ...jobs.map((x) => [x.job_id, x.state] as [string, string]),
      ...approvals.map((x) => [x.approval_id, x.state] as [string, string]),
      ...access.map((x) => [x.request_id, x.status] as [string, string]),
    ]);
  }, [jobs, approvals, access]);
  const waiting = (approvals ?? []).filter((a) => a.state === "pending").length + (access ?? []).filter((r) => r.status === "pending").length;
  return (
    <div className="space-y-4">
      <Card title="Updates">
        <p className="text-sm">
          {waiting > 0 ? <Pill tone="amber">{waiting} waiting for the owner</Pill> : <Pill>nothing waiting</Pill>}{" "}
          {(jobs ?? []).filter((j) => !FINISHED.has(j.state)).length} jobs running or queued.
        </p>
        {updates.length > 0 ? (
          <ul aria-label="Recent updates" className="mt-2 space-y-1 text-sm">
            {updates.map((u) => <li key={`${u.key}-${u.text}`}><Pill tone={u.tone}>{u.text}</Pill></li>)}
          </ul>
        ) : <p className="mt-2 text-xs text-slate-500">Changes appear here while this page is open (checked every 15 seconds while it is visible).</p>}
      </Card>
      <Tabs label="Automation" about="Agents, workflows and schedules run on this Spark as your own jobs. Steps that need an approval wait for the owner." tabs={[
        { name: "Agents", icon: "models", shown: tools.has("list_agents"), view: <Agents tools={tools} onApproval={refresh} /> },
        { name: "Workflows", icon: "automation", shown: tools.has("list_workflows"), view: <Workflows tools={tools} onScheduled={() => setVersion((v) => v + 1)} onApproval={refresh} /> },
        { name: "Computer", icon: "sessions", shown: tools.has("execute_browser_task"), view: <BrowserTasks jobs={jobs} onApproval={refresh} /> },
        { name: "Schedules", icon: "history", shown: tools.has("list_schedules"), view: <Schedules version={version} /> },
        { name: "Activity", icon: "panel", shown: tools.has("list_my_jobs"), view: <History jobs={jobs} onChanged={refresh} /> },
        { name: "Approvals", icon: "shield", shown: tools.has("list_my_approvals") || tools.has("get_access_status"), view: <Approvals approvals={approvals} access={access} tools={tools} onChanged={refresh} /> },
      ]} />
    </div>
  );
}
