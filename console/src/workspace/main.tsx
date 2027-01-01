// The private AI workspace (W1, ADR-0035). A person's own screen onto this Spark: what they may
// use, the models behind it, their preferences, their sessions. Every answer comes from the
// workspace API, which asks the gateway under the same policies as an MCP host; nothing here
// decides who may do what. Nothing is stored in the browser except the app's own static files,
// which the service worker keeps for offline start-up (never an API answer).

import { StrictMode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";

import {
  ApiError,
  FINISHED,
  SIGNED_OUT,
  api,
  describe,
  tool,
  setCsrf,
  type Asked,
  type Backend,
  type BrowserSession,
  type MemoryItem,
  type Model,
  type MyJob,
  type Preferences,
  type Session,
  type Status,
  type Tool,
} from "./api";
import { Chat } from "./chat";
import { Automation } from "./automation";
import { nameOf } from "./assist";
import { IN_THE_CHAT, openChat } from "./handoff";
import { Icon, Logo } from "./icons";
import { Knowledge, Studio } from "./knowledge";
import { StructuredOutput } from "./structured";
import { VoiceIndicator, useVoiceSession } from "./voice";
import { Live, clock, liveSessions, useCountdown, type LiveState } from "./live";
import "./workspace.css";

type Section = "home" | "chat" | "knowledge" | "studio" | "structured" | "automation" | "live" | "tools" | "models" | "settings" | "sessions";
const TITLES: Record<Section, string> = {
  home: "Home",
  chat: "Chat",
  knowledge: "Knowledge",
  studio: "Studio",
  structured: "Structured output",
  automation: "Automation",
  live: "Live",
  tools: "Tools",
  models: "Models",
  settings: "Settings",
  sessions: "Sessions",
};
/** The side bar's order; what a person may not use is left out. */
const RAIL: Section[] = ["home", "chat", "knowledge", "studio", "structured", "automation", "live", "tools", "models"];
const RAIL_LOW: Section[] = ["settings", "sessions"];
const DEFAULTS: Preferences = { theme: "system", text_preference: "quality", reduce_motion: false, memory_enabled: false, notify_finished: false };
/** On a phone the bottom bar holds at most this many sections, in this order, plus "More". */
const PHONE_FIRST: Section[] = ["home", "chat", "live", "automation"];
const PHONE_SLOTS = 4;
/** The only text a notification ever carries: phones show it on the lock screen (ADR-0044). */
const FINISHED_NOTICE = "A job finished. Open the workspace to see it.";
type Connection = "online" | "offline" | "checking";

function sectionFromHash(allowed: string[]): Section {
  const wanted = window.location.hash.replace(/^#\/?/, "").split("/")[0] as Section;
  return allowed.includes(wanted) ? wanted : "home";
}

function applyPreferences(p: Preferences): void {
  const dark =
    p.theme === "dark" ||
    (p.theme === "system" && window.matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  document.documentElement.classList.toggle("reduce-motion", p.reduce_motion);
}

function ago(seconds: number): string {
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  return `${Math.floor(seconds / 3600)} h ago`;
}

// --- small pieces -------------------------------------------------------------------------

function Badge({ children, tone = "slate" }: { children: ReactNode; tone?: "slate" | "green" | "amber" | "red" | "indigo" }) {
  const tones = {
    slate: "bg-slate-200 text-slate-800 dark:bg-slate-800 dark:text-slate-200",
    green: "bg-emerald-100 text-emerald-900 dark:bg-emerald-900/50 dark:text-emerald-200",
    amber: "bg-amber-100 text-amber-900 dark:bg-amber-900/50 dark:text-amber-200",
    red: "bg-rose-100 text-rose-900 dark:bg-rose-900/50 dark:text-rose-200",
    indigo: "bg-indigo-100 text-indigo-900 dark:bg-indigo-900/50 dark:text-indigo-200",
  };
  return <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ${tones[tone]}`}>{children}</span>;
}

function Card({ title, children }: { title?: string; children: ReactNode }) {
  return (
    <section className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5 dark:border-slate-800 dark:bg-slate-900">
      {title && <h2 className="mb-3 text-base font-semibold">{title}</h2>}
      {children}
    </section>
  );
}

function Notice({ children, tone = "amber" }: { children: ReactNode; tone?: "amber" | "red" }) {
  const style =
    tone === "red"
      ? "border-rose-300 bg-rose-50 text-rose-900 dark:border-rose-800 dark:bg-rose-950 dark:text-rose-100"
      : "border-amber-300 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-100";
  return (
    <p role="alert" className={`rounded-xl border px-4 py-3 text-sm ${style}`}>
      {children}
    </p>
  );
}

function stateTone(state: string): "green" | "amber" | "red" | "slate" {
  if (state === "ready" || state === "ok") return "green";
  if (state === "cold" || state === "degraded") return "amber";
  if (state === "unavailable" || state === "stopped") return "red";
  return "slate";
}

function ConnectionPill({ connection, status }: { connection: Connection; status: Status | null }) {
  if (connection === "offline") return <Badge tone="red">Offline</Badge>;
  if (connection === "checking" || status === null) return <Badge>Connecting…</Badge>;
  if (status.emergency_stop) return <Badge tone="red">Emergency stop</Badge>;
  return <Badge tone={stateTone(status.state)}>{status.state === "ok" ? "Connected" : `Connected, ${status.state}`}</Badge>;
}

// --- screens ------------------------------------------------------------------------------

function Home({ session, status, tools, connection, jobs }: { session: Session; status: Status | null; tools: Tool[] | null; connection: Connection; jobs: MyJob[] | null }) {
  const [words, setWords] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const writes = tools?.filter((t) => t.kind === "write").length ?? 0;
  const running = (jobs ?? []).filter((j) => !FINISHED.has(j.state)).length;
  const chat = session.sections.includes("chat");
  const ask = () => { if (words.trim()) openChat(words.trim()).catch((e: unknown) => setProblem(describe(e))); };
  const places = ([["knowledge", "Files, documents, answers with sources"], ["studio", "Pictures, video and sound"], ["automation", "Agents, workflows, schedules"], ["live", "Live camera session"]] as [Section, string][]).filter(([s]) => session.sections.includes(s));
  return (
    <div className="space-y-4">
      {status?.emergency_stop && <Notice tone="red">The owner has stopped all work on this Spark. Only status questions are answered until it is lifted.</Notice>}
      {chat && (
        <section className="rounded-2xl bg-rail p-5 text-white sm:p-7">
          <h2 className="text-2xl font-bold tracking-tight">What do you need?</h2>
          <p className="mt-1 text-sm text-slate-300">Ask in plain words. It runs on this Spark, never in a cloud.</p>
          <form className="mt-4 flex flex-col gap-2 sm:flex-row" onSubmit={(e) => { e.preventDefault(); ask(); }}>
            <input aria-label="Your question" value={words} maxLength={2000} onChange={(e) => setWords(e.target.value)} placeholder="For example: summarise my documents"
              className="min-w-0 flex-1 rounded-xl border border-white/20 bg-white/10 px-4 py-3 text-sm placeholder:text-slate-300" />
            <button type="submit" disabled={!words.trim()} className="rounded-xl bg-indigo-500 px-5 py-3 text-sm font-medium hover:bg-indigo-400 disabled:opacity-60">Open in the chat</button>
          </form>
          {problem && <p role="alert" className="mt-2 text-sm text-amber-200">{problem}</p>}
        </section>
      )}
      {places.length > 0 && (
        <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {places.map(([s, about]) => (
            <li key={s}>
              <button type="button" onClick={() => { window.location.hash = `#/${s}`; }} className="flex h-full w-full flex-col gap-2 rounded-2xl border border-slate-200 bg-white p-4 text-left hover:border-indigo-400 dark:border-slate-800 dark:bg-slate-900">
                <span className="text-indigo-600 dark:text-indigo-300"><Icon name={s} className="h-6 w-6" /></span>
                <span className="font-semibold">{TITLES[s]}</span>
                <span className="text-sm text-slate-600 dark:text-slate-300">{about}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Welcome">
          <p className="text-sm text-slate-600 dark:text-slate-300">
            Signed in as <strong className="text-slate-900 dark:text-slate-100">{session.user_id}</strong>
            {session.roles.length > 0 && <> ({session.roles.join(", ")})</>}. Everything you do here runs on this
            Spark under the same policies as your MCP tools. Nothing is sent to a cloud model.
          </p>
          {session.purpose && (
            <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
              Current grant purpose: <Badge tone="indigo">{session.purpose}</Badge>
            </p>
          )}
        </Card>
        <Card title="This Spark">
          <dl className="grid grid-cols-2 gap-y-2 text-sm">
            <dt className="text-slate-500 dark:text-slate-400">Connection</dt>
            <dd><ConnectionPill connection={connection} status={status} /></dd>
            {jobs !== null && (
              <>
                <dt className="text-slate-500 dark:text-slate-400">Your jobs</dt>
                <dd>
                  {session.sections.includes("automation") ? <a href="#/automation" className="underline">{running === 1 ? "1 running or waiting" : `${running} running or waiting`}</a> : `${running} running or waiting`}
                </dd>
              </>
            )}
            <dt className="text-slate-500 dark:text-slate-400">Tools you may use</dt>
            <dd>{tools === null ? "…" : `${tools.length} (${writes} that change something)`}</dd>
            <dt className="text-slate-500 dark:text-slate-400">Device</dt>
            <dd className="break-all">{session.device_id} {session.device_enrolled ? <Badge tone="green">enrolled</Badge> : <Badge tone="red">not enrolled</Badge>}</dd>
          </dl>
        </Card>
      </div>
    </div>
  );
}

function Tools({ tools, error }: { tools: Tool[] | null; error: string | null }) {
  const [query, setQuery] = useState("");
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (tools ?? []).filter((t) => !q || t.name.includes(q) || t.description.toLowerCase().includes(q));
  }, [tools, query]);
  const groups = [...new Set(shown.map((t) => t.group))];
  if (error) return <Notice>{error}</Notice>;
  if (tools === null) return <p>Loading…</p>;
  return (
    <div className="space-y-4">
      <label className="block">
        <span className="sr-only">Search tools</span>
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search tools"
          className="w-full rounded-xl border border-slate-300 bg-white px-4 py-2 text-sm dark:border-slate-700 dark:bg-slate-900"
        />
      </label>
      {groups.length === 0 && <p className="text-sm">No tool matches.</p>}
      {groups.map((group) => (
        <Card key={group} title={group}>
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {shown.filter((t) => t.group === group).map((t) => (
              <li key={t.name} className="py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-sm font-semibold">{nameOf(t.name)}</span>
                  <code className="text-xs text-slate-500 dark:text-slate-400">{t.name}</code>
                  {t.kind === "write" ? <Badge tone="amber">changes something</Badge> : <Badge>read only</Badge>}
                  {t.destructive && <Badge tone="red">can delete</Badge>}
                </div>
                <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">{t.description}</p>
              </li>
            ))}
          </ul>
        </Card>
      ))}
    </div>
  );
}

function Models() {
  const [data, setData] = useState<{ models: Model[]; backends: Backend[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.get<{ models: Model[]; backends: Backend[] }>("models").then(setData, (e: unknown) => setError(describe(e)));
  }, []);
  if (error) return <Notice>{error}</Notice>;
  if (data === null) return <p>Loading…</p>;
  return (
    <div className="space-y-4">
      <Card title="Models behind your tools">
        {data.models.length === 0 ? (
          <p className="text-sm">None of your tools uses a local model.</p>
        ) : (
          <ul className="grid gap-3 sm:grid-cols-2">
            {data.models.map((m) => (
              <li key={m.id} className="rounded-xl border border-slate-200 p-3 dark:border-slate-800">
                <p className="font-semibold">{m.id}</p>
                <p className="text-xs text-slate-500 dark:text-slate-400">{m.kind.replaceAll("_", " ")} · {m.licence}</p>
                <p className="mt-2 flex flex-wrap gap-1">{m.tools.map((t) => <Badge key={t}>{t}</Badge>)}</p>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Inference backends">
        {data.backends.length === 0 ? (
          <p className="text-sm">No backend is shown for your tools.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase text-slate-500 dark:text-slate-400">
                <tr><th className="py-2 pr-3">Backend</th><th className="pr-3">Engine</th><th className="pr-3">Model</th><th className="pr-3">State</th><th>Label</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {data.backends.map((b) => (
                  <tr key={b.id}>
                    <td className="py-2 pr-3 font-medium">{b.id}</td>
                    <td className="pr-3">{b.engine}</td>
                    <td className="pr-3">{b.model} <span className="text-xs text-slate-500">{b.precision}</span></td>
                    <td className="pr-3"><Badge tone={stateTone(b.state)}>{b.state === "cold" ? "starts on use" : b.state}</Badge></td>
                    <td>{b.support}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

function Choice<T extends string>({ legend, value, options, onChange }: { legend: string; value: T; options: [T, string][]; onChange: (v: T) => void }) {
  return (
    <fieldset>
      <legend className="mb-2 text-sm font-medium">{legend}</legend>
      <div className="flex flex-wrap gap-2">
        {options.map(([v, label]) => (
          <label key={v} className={`cursor-pointer rounded-xl border px-3 py-2 text-sm ${value === v ? "border-indigo-500 bg-indigo-50 dark:bg-indigo-950" : "border-slate-300 dark:border-slate-700"}`}>
            <input type="radio" className="sr-only" name={legend} checked={value === v} onChange={() => onChange(v)} />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Memory() {
  const [items, setItems] = useState<MemoryItem[] | null>(null);
  const [draft, setDraft] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => {
    api.get<{ items: MemoryItem[] }>("memory").then((r) => setItems(r.items), (e: unknown) => setMessage(describe(e)));
  }, []);
  useEffect(load, [load]);
  const add = () => {
    const body = draft.trim();
    if (!body) return;
    api.post("memory", { body }).then(() => { setDraft(""); load(); }, (e: unknown) => setMessage(describe(e)));
  };
  const remove = (id: string) => api.remove(`memory/${id}`).then(load, (e: unknown) => setMessage(describe(e)));
  return (
    <Card title="Saved notes">
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-300">
        Short notes you write yourself (at most 20). With memory on, they are given to the local text model as context for your
        own text messages. They are never shown to the planner, to other people or to anything outside this Spark.
      </p>
      {message && <p role="status" className="mb-2 text-sm">{message}</p>}
      <ul className="divide-y divide-slate-100 dark:divide-slate-800">
        {(items ?? []).map((i) => (
          <li key={i.id} className="flex items-center justify-between gap-2 py-2 text-sm">
            <span className="min-w-0 break-words">{i.body}</span>
            <button type="button" onClick={() => remove(i.id)} className="rounded-lg border border-slate-300 px-3 py-1 text-sm dark:border-slate-700">Delete</button>
          </li>
        ))}
      </ul>
      <div className="mt-3 flex gap-2">
        <input aria-label="New note" value={draft} maxLength={300} onChange={(e) => setDraft(e.target.value)} placeholder="For example: I report in USD"
          className="min-w-0 flex-1 rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm dark:border-slate-700 dark:bg-slate-900" />
        <button type="button" onClick={add} className="rounded-xl border border-slate-300 px-4 py-2 text-sm dark:border-slate-700">Add note</button>
      </div>
    </Card>
  );
}

/** Whether this browser can show a notification now (permission is the browser's own). */
function canNotify(): boolean {
  return "Notification" in window && Notification.permission === "granted";
}

function Settings({ preferences, onSaved, memoryAllowed, jobsAllowed }: { preferences: Preferences; onSaved: (p: Preferences) => void; memoryAllowed: boolean; jobsAllowed: boolean }) {
  const [draft, setDraft] = useState(preferences);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    setDraft(preferences);
  }, [preferences]);
  const save = () => {
    setMessage(null);
    api.put<Preferences>("preferences", draft).then(
      (saved) => {
        onSaved(saved);
        setMessage("Saved.");
      },
      (e: unknown) => setMessage(describe(e)),
    );
  };
  return (
    <Card title="Preferences">
      <div className="space-y-5">
        <Choice legend="Theme" value={draft.theme} options={[["system", "Same as this device"], ["light", "Light"], ["dark", "Dark"]]} onChange={(theme) => setDraft({ ...draft, theme })} />
        <Choice
          legend="Text generation"
          value={draft.text_preference}
          options={[["quality", "Best quality (Qwen4)"], ["speed", "Fastest measured backend"]]}
          onChange={(text_preference) => setDraft({ ...draft, text_preference })}
        />
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={draft.reduce_motion} onChange={(e) => setDraft({ ...draft, reduce_motion: e.target.checked })} />
          Reduce motion
        </label>
        {jobsAllowed && (
          <div>
            <label className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={draft.notify_finished}
                onChange={(e) => {
                  const on = e.target.checked;
                  setDraft({ ...draft, notify_finished: on });
                  // The browser asks only now, from this click; never on page load.
                  if (on && "Notification" in window && Notification.permission === "default") void Notification.requestPermission();
                }}
              />
              Tell me on this device when a job finishes
            </label>
            <p className="ml-6 mt-1 text-xs text-slate-500 dark:text-slate-400">
              Only while a workspace page is open. The message never says which job or what it found, because phones show it on the lock screen.
              {"Notification" in window && Notification.permission === "denied" && " This browser blocks notifications for this site."}
              {!("Notification" in window) && " This browser cannot show notifications."}
            </p>
          </div>
        )}
        {memoryAllowed && (
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.memory_enabled} onChange={(e) => setDraft({ ...draft, memory_enabled: e.target.checked })} />
            Use my saved notes as context for text messages
          </label>
        )}
        <div className="flex items-center gap-3">
          <button type="button" onClick={save} className="rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500">
            Save
          </button>
          {message && <span role="status" className="text-sm">{message}</span>}
        </div>
      </div>
    </Card>
  );
}

type InstallPrompt = Event & { prompt: () => Promise<void>; userChoice: Promise<{ outcome: string }> };

function Install() {
  const [offer, setOffer] = useState<InstallPrompt | null>(null);
  const [installed, setInstalled] = useState(() => window.matchMedia("(display-mode: standalone)").matches);
  useEffect(() => {
    const offered = (e: Event) => { e.preventDefault(); setOffer(e as InstallPrompt); };
    const done = () => { setInstalled(true); setOffer(null); };
    window.addEventListener("beforeinstallprompt", offered);
    window.addEventListener("appinstalled", done);
    return () => { window.removeEventListener("beforeinstallprompt", offered); window.removeEventListener("appinstalled", done); };
  }, []);
  return (
    <Card title="Install as an app">
      {installed ? (
        <p className="text-sm">Installed: the workspace is running as an app on this device.</p>
      ) : offer ? (
        <button type="button" onClick={() => void offer.prompt().then(() => setOffer(null))} className="rounded-xl border border-slate-300 px-4 py-2 text-sm dark:border-slate-700">
          Install the workspace
        </button>
      ) : (
        <p className="text-sm text-slate-600 dark:text-slate-300">
          Use your browser's menu: on an iPhone or iPad, Share, then Add to Home Screen; elsewhere, Install app. The installed app keeps only
          its own files and always asks this Spark for your data.
        </p>
      )}
    </Card>
  );
}

function Sessions() {
  const [listed, setListed] = useState<{ sessions: BrowserSession[]; device_id: string } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => {
    api.get<{ sessions: BrowserSession[]; device_id: string }>("sessions").then(setListed, (e: unknown) => setMessage(describe(e)));
  }, []);
  useEffect(load, [load]);
  const end = (handle: string) =>
    api.remove(`sessions/${encodeURIComponent(handle)}`).then(load, (e: unknown) => setMessage(describe(e)));
  const endOthers = () =>
    api.post<{ ended: number }>("sessions/end-others", {}).then(
      (r) => {
        setMessage(r.ended === 1 ? "Ended 1 other session." : `Ended ${r.ended} other sessions.`);
        load();
      },
      (e: unknown) => setMessage(describe(e)),
    );
  return (
    <Card title="Your workspace sessions">
      {message && <p role="status" className="mb-3 text-sm">{message}</p>}
      {listed === null ? (
        <p>Loading…</p>
      ) : (
        <>
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {listed.sessions.map((s) => (
              <li key={s.handle} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <div>
                  <p className="text-sm font-medium">
                    {s.label} {s.current && <Badge tone="green">this browser</Badge>} <Badge>{s.address === "tailnet" ? "over Tailscale" : "on the Spark"}</Badge>
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">Signed in {ago(s.started_seconds_ago)}, last used {ago(s.seen_seconds_ago)}</p>
                </div>
                {!s.current && (
                  <button type="button" onClick={() => end(s.handle)} className="rounded-lg border border-slate-300 px-3 py-1 text-sm dark:border-slate-700">
                    Sign out
                  </button>
                )}
              </li>
            ))}
          </ul>
          <div className="mt-4 flex flex-wrap items-center gap-3">
            <button type="button" onClick={endOthers} className="rounded-xl border border-rose-300 px-4 py-2 text-sm text-rose-800 dark:border-rose-800 dark:text-rose-200">
              Sign out all other sessions
            </button>
            <span className="text-xs text-slate-500 dark:text-slate-400">Device: {listed.device_id}. Devices are enrolled by the owner.</span>
          </div>
        </>
      )}
    </Card>
  );
}

// --- the shell ----------------------------------------------------------------------------

/** A red indicator on every screen while one of the person's live sessions runs (ADR-0044). */
function LiveIndicator({ job, onChanged }: { job: MyJob; onChanged: () => void }) {
  const [left, setLeft] = useState<number | null | undefined>(undefined);
  useEffect(() => {
    const read = () =>
      tool<LiveState>("get_vision_observations", { session_id: job.job_id }).then(
        (r) => { setLeft(r.seconds_left ?? null); if (FINISHED.has(r.state)) onChanged(); },
        () => undefined,
      );
    void read();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void read(); }, 15_000);
    return () => window.clearInterval(t);
  }, [job.job_id, onChanged]);
  const counted = useCountdown(left);
  const stop = () => tool("stop_vision_session", { session_id: job.job_id }).then(onChanged, () => undefined);
  return (
    <span role="group" aria-label="Live camera session" className="inline-flex items-center gap-2 rounded-full bg-rose-600 py-0.5 pl-2 pr-1 text-xs font-semibold text-white">
      <a href="#/live" className="whitespace-nowrap"><span aria-hidden="true">● </span>Live{counted !== null ? ` ${clock(counted)}` : ""}</a>
      <button type="button" onClick={stop} className="rounded-full bg-white/20 px-2 py-0.5 hover:bg-white/30">Stop</button>
    </span>
  );
}

/** The person's own jobs, checked every 15 seconds while the page is visible (ADR-0044). */
function useMyJobs(enabled: boolean): [MyJob[] | null, () => void] {
  const [jobs, setJobs] = useState<MyJob[] | null>(null);
  // Always the page's own request: an action that makes it look again was a request itself.
  const refresh = useCallback(() => {
    if (!enabled) return;
    tool<{ jobs: MyJob[] }>("list_my_jobs", {}, { background: true }).then((r) => setJobs(r.jobs), () => undefined);
  }, [enabled]);
  useEffect(() => {
    if (!enabled) return setJobs(null);
    refresh();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") refresh(); }, 15_000);
    const back = () => { if (document.visibilityState === "visible") refresh(); };
    document.addEventListener("visibilitychange", back);
    return () => { window.clearInterval(t); document.removeEventListener("visibilitychange", back); };
  }, [enabled, refresh]);
  return [jobs, refresh];
}

/** A content-free notice when a job this page saw running has finished, if the person chose it.
 * Gives how often that happened to other work than the chat's own, for a voice session to say. */
function useFinishedNotice(jobs: MyJob[] | null, on: boolean): number {
  const seen = useRef<Map<string, string> | null>(null);
  const [others, setOthers] = useState(0);
  useEffect(() => {
    if (jobs === null) return;
    const before = seen.current;
    seen.current = new Map(jobs.map((j) => [j.job_id, j.state]));
    if (before === null) return;
    const finished = jobs.filter((j) => { const was = before.get(j.job_id); return was !== undefined && !FINISHED.has(was) && FINISHED.has(j.state); });
    if (finished.some((j) => !IN_THE_CHAT.has(j.tool))) setOthers((n) => n + 1);
    if (finished.length === 0 || !on || !canNotify()) return;
    const show = (r: ServiceWorkerRegistration | undefined): void => {
      const options = { body: FINISHED_NOTICE, tag: "pel-job-finished" };
      if (r) void r.showNotification("MCP-PEL", options).catch(() => undefined);
      else new Notification("MCP-PEL", options); // eslint-disable-line no-new
    };
    if ("serviceWorker" in navigator) navigator.serviceWorker.getRegistration().then(show, () => show(undefined));
    else show(undefined);
  }, [jobs, on]);
  return others;
}

function SignIn({ reason }: { reason: string | null }) {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-4 p-6">
      <span className="flex h-14 w-14 items-center justify-center rounded-2xl bg-rail text-white"><Logo /></span>
      <h1 className="text-2xl font-semibold">MCP-PEL Workspace</h1>
      <p className="text-sm text-slate-600 dark:text-slate-300">Your private AI workspace on this DGX Spark. Sign in with your MCP-PEL account.</p>
      {reason && <Notice>{reason}</Notice>}
      <a href="auth/login" className="rounded-xl bg-indigo-600 px-4 py-3 text-center font-medium text-white hover:bg-indigo-500">
        Sign in
      </a>
    </main>
  );
}

function NotSignedOut({ onRetry }: { onRetry: () => void }) {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-4 p-6">
      <h1 className="text-2xl font-semibold">Sign-out not confirmed</h1>
      <Notice tone="red">
        The Spark did not confirm that you are signed out. Your session may still be open there. This page has cleared what it showed.
      </Notice>
      <button type="button" onClick={onRetry} className="rounded-xl bg-indigo-600 px-4 py-3 text-center font-medium text-white hover:bg-indigo-500">
        Try again
      </button>
      <p className="text-sm text-slate-600 dark:text-slate-300">If it keeps failing, close this browser. A session nobody uses ends by itself after 15 minutes.</p>
    </main>
  );
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [gate, setGate] = useState<"loading" | "signin" | "forbidden" | "offline" | "ready" | "leaving" | "unconfirmed">("loading");
  const [status, setStatus] = useState<Status | null>(null);
  const [connection, setConnection] = useState<Connection>("checking");
  const [tools, setTools] = useState<Tool[] | null>(null);
  const [toolsError, setToolsError] = useState<string | null>(null);
  const [preferences, setPreferences] = useState<Preferences>(DEFAULTS);
  const [section, setSection] = useState<Section>("home");
  const toolNames = useMemo(() => new Set((tools ?? []).map((t) => t.name)), [tools]);
  const [more, setMore] = useState(false);
  const jobsAllowed = toolNames.has("list_my_jobs");
  const [jobs, refreshJobs] = useMyJobs(gate === "ready" && jobsAllowed);
  const voice = useVoiceSession(gate === "ready" && session?.voice ? jobs : null, refreshJobs);
  const finished = useFinishedNotice(jobs, preferences.notify_finished);

  // W6: any request that finds the session ended closes the page at once and forgets what it
  // showed; a first visit that is simply not signed in says nothing about an ended session.
  const gateRef = useRef(gate);
  gateRef.current = gate;
  const [ended, setEnded] = useState(false);
  useEffect(() => {
    const signedOut = () => {
      if (gateRef.current === "ready") setEnded(true);
      setSession(null);
      setTools(null);
      setStatus(null);
      setGate("signin");
    };
    window.addEventListener(SIGNED_OUT, signedOut);
    return () => window.removeEventListener(SIGNED_OUT, signedOut);
  }, []);

  const start = useCallback((asked: Asked = {}) => {
    api.get<Session>("session", asked).then(
      (s) => {
        setCsrf(s.csrf);
        setSession(s);
        setSection(sectionFromHash(s.sections));
        setGate("ready");
        api.get<Preferences>("preferences", asked).then((p) => {
          setPreferences(p);
          applyPreferences(p);
        }, () => undefined);
        api.get<{ tools: Tool[] }>("capabilities", asked).then((r) => setTools(r.tools), (e: unknown) => setToolsError(describe(e)));
      },
      (e: unknown) => {
        if (e instanceof ApiError && e.status === 403) setGate("forbidden");
        else if (e instanceof ApiError && e.status === 0) setGate("offline");
        else setGate("signin");
      },
    );
  }, []);
  useEffect(() => start(), [start]);
  // The connection was lost while the page was still loading: try again when it returns.
  useEffect(() => {
    if (gate !== "offline") return;
    const again = () => start({ background: true });
    const timer = window.setInterval(again, 20_000);
    window.addEventListener("online", again);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("online", again);
    };
  }, [gate, start]);
  useEffect(() => {
    applyPreferences(preferences);
  }, [preferences]);

  // Connection status: the server's own answer, every 20 seconds and when the network returns.
  useEffect(() => {
    if (gate !== "ready") return;
    const check = () => {
      setConnection((c) => (c === "offline" ? "checking" : c));
      api.get<Status>("status", { background: true }).then(
        (s) => {
          setStatus(s);
          setConnection("online");
        },
        (e: unknown) => {
          if (e instanceof ApiError && e.status === 401) setGate("signin");
          else setConnection("offline");
        },
      );
    };
    check();
    const timer = window.setInterval(check, 20_000);
    const offline = () => setConnection("offline");
    window.addEventListener("online", check);
    window.addEventListener("offline", offline);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("online", check);
      window.removeEventListener("offline", offline);
    };
  }, [gate]);

  useEffect(() => {
    const onHash = () => { setMore(false); if (session) setSection(sectionFromHash(session.sections)); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [session]);

  // What was on the screen goes at once; "signed out" is said only when the Spark confirmed it.
  const signOut = () => {
    setGate("leaving");
    setSession(null);
    setTools(null);
    setStatus(null);
    void api.signOut().then((done) => setGate(done ? "signin" : "unconfirmed"));
  };

  if (gate === "loading") return <p className="p-6">Loading…</p>;
  if (gate === "signin") return <SignIn reason={ended ? "Your session has ended. Sign in again." : null} />;
  if (gate === "offline") return <SignIn reason="The Spark cannot be reached. You are offline or the gateway is stopped." />;
  if (gate === "leaving") return <p role="status" className="p-6">Signing out…</p>;
  if (gate === "unconfirmed") return <NotSignedOut onRetry={signOut} />;
  if (gate === "forbidden")
    return <SignIn reason="The workspace is not available for your account or this device." />;
  if (session === null) return null;

  const nav = session.sections.filter((s): s is Section => s in TITLES);
  const first = [...PHONE_FIRST.filter((s) => nav.includes(s)), ...nav.filter((s) => !PHONE_FIRST.includes(s))].slice(0, PHONE_SLOTS);
  const rest = nav.filter((s) => !first.includes(s));
  const running = toolNames.has("stop_vision_session") ? liveSessions(jobs) : [];
  const busy = (jobs ?? []).filter((j) => !FINISHED.has(j.state)).length;
  const newTask = () => { openChat().catch((e: unknown) => setToolsError(describe(e))); };
  return (
    <div className="min-h-screen md:flex">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 dark:focus:bg-slate-900">
        Skip to content
      </a>
      <nav aria-label="Workspace" className="hidden bg-rail text-slate-200 md:sticky md:top-0 md:flex md:h-screen md:w-60 md:shrink-0 md:flex-col md:overflow-y-auto">
        <p className="flex items-center gap-3 px-5 pt-5 pb-4 text-white"><Logo /><span><span className="block text-lg font-bold leading-tight tracking-wide">MCP-PEL</span><span className="block text-xs text-slate-300">Private workspace</span></span></p>
        {nav.includes("chat") && (
          <div className="px-3 pb-4"><button type="button" onClick={newTask} className="flex w-full items-center justify-center gap-2 rounded-xl bg-indigo-500 px-3 py-2.5 text-sm font-semibold text-white hover:bg-indigo-400"><Icon name="plus" />New task</button></div>
        )}
        {[RAIL, RAIL_LOW].map((group, i) => (
          <ul key={i} className={`space-y-1 px-3 ${i === 1 ? "mt-auto border-t border-white/10 pt-3" : ""}`}>
            {group.filter((s) => nav.includes(s)).map((s) => (
              <li key={s}>
                <a href={`#/${s}`} aria-current={section === s ? "page" : undefined}
                  className={`flex items-center gap-3 whitespace-nowrap rounded-xl px-3 py-2 text-sm ${section === s ? "bg-white/15 font-semibold text-white" : "text-slate-200 hover:bg-white/10"}`}>
                  <Icon name={s} />{TITLES[s]}
                </a>
              </li>
            ))}
          </ul>
        ))}
        <div className="flex items-center gap-3 px-5 py-4">
          <span aria-hidden="true" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-indigo-400 text-sm font-bold text-white">{session.user_id.replace(/^user-/, "").slice(0, 2).toUpperCase()}</span>
          <span className="min-w-0 text-sm"><span className="block truncate text-white">{session.user_id.replace(/^user-/, "")}</span><span className="block truncate text-xs text-slate-300">{session.roles.join(", ").replaceAll("_", " ")}</span></span>
        </div>
      </nav>
      {/* On a phone: up to four sections at the bottom, the rest behind More (ADR-0044). */}
      <nav aria-label="Workspace on a phone" className="fixed inset-x-0 bottom-0 z-40 border-t border-slate-200 bg-white/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden dark:border-slate-800 dark:bg-slate-950/95">
        {more && (
          <ul aria-label="More sections" className="grid grid-cols-2 gap-1 border-b border-slate-200 p-2 dark:border-slate-800">
            {rest.map((s) => (
              <li key={s}>
                <a href={`#/${s}`} aria-current={section === s ? "page" : undefined} className={`block rounded-xl px-3 py-3 text-sm ${section === s ? "bg-indigo-50 font-semibold text-indigo-900 dark:bg-indigo-950 dark:text-indigo-100" : "text-slate-700 dark:text-slate-200"}`}>
                  {TITLES[s]}
                </a>
              </li>
            ))}
          </ul>
        )}
        <ul className="flex justify-around">
          {first.map((s) => (
            <li key={s} className="flex-1">
              <a
                href={`#/${s}`}
                aria-current={section === s ? "page" : undefined}
                className={`block whitespace-nowrap px-1 py-3 text-center text-sm ${section === s ? "font-semibold text-indigo-700 dark:text-indigo-300" : "text-slate-600 dark:text-slate-300"}`}
              >
                {TITLES[s]}
              </a>
            </li>
          ))}
          {rest.length > 0 && (
            <li className="flex-1">
              <button
                type="button"
                aria-expanded={more}
                onClick={() => setMore((m) => !m)}
                className={`block w-full px-1 py-3 text-center text-sm ${more || rest.includes(section) ? "font-semibold text-indigo-700 dark:text-indigo-300" : "text-slate-600 dark:text-slate-300"}`}
              >
                More
              </button>
            </li>
          )}
        </ul>
      </nav>
      <div className="min-w-0 flex-1 pb-24 md:pb-0">
        <header className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-slate-200 bg-white px-4 py-2.5 sm:px-6 dark:border-slate-800 dark:bg-slate-900">
          <div className="flex min-w-0 items-center gap-2 text-slate-500 dark:text-slate-400"><Icon name={section} /><Icon name="arrow" className="h-3.5 w-3.5" />
            <h1 className="truncate text-base font-semibold text-slate-900 dark:text-slate-100">{TITLES[section]}</h1></div>
          <div className="flex flex-wrap items-center justify-end gap-2 sm:gap-3">
            {voice && <VoiceIndicator voice={voice} onChanged={refreshJobs} />}
            {running.map((j) => <LiveIndicator key={j.job_id} job={j} onChanged={refreshJobs} />)}
            {jobsAllowed && busy > 0 && <span className="text-sm">Jobs <strong className="text-amber-700 dark:text-amber-300">({busy})</strong></span>}
            <span className="hidden items-center gap-1.5 rounded-lg border border-slate-300 px-2.5 py-1 text-xs lg:inline-flex dark:border-slate-700"><Icon name="lock" className="h-3.5 w-3.5" />Private session</span>
            <span aria-live="polite"><ConnectionPill connection={connection} status={status} /></span>
            <button type="button" onClick={signOut} className="rounded-lg border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              Sign out
            </button>
          </div>
        </header>
        <main id="main" className={`mx-auto space-y-4 p-4 sm:p-6 ${section === "chat" ? "max-w-[110rem]" : "max-w-6xl"}`}>
          {connection === "offline" && <Notice>Offline: showing what was last loaded. Changes need a connection.</Notice>}
          {section === "home" && <Home session={session} status={status} tools={tools} connection={connection} jobs={jobsAllowed ? jobs : null} />}
          {section === "tools" && <Tools tools={tools} error={toolsError} />}
          {section === "models" && <Models />}
          {section === "chat" && <Chat preference={preferences.text_preference} voice={session.voice ? { session: voice, refresh: refreshJobs, finished } : null} tools={tools ?? []} />}
          {section === "knowledge" && <Knowledge tools={toolNames} />}
          {section === "studio" && <Studio tools={toolNames} />}
          {section === "structured" && <StructuredOutput />}
          {section === "automation" && tools !== null && <Automation tools={toolNames} jobs={jobsAllowed ? jobs : []} refreshJobs={refreshJobs} />}
          {section === "live" && <Live jobs={jobsAllowed ? jobs : []} refreshJobs={refreshJobs} />}
          {section === "settings" && (
            <>
              <Settings preferences={preferences} onSaved={setPreferences} memoryAllowed={session.memory_allowed} jobsAllowed={jobsAllowed} />
              {session.memory_allowed && <Memory />}
              <Install />
            </>
          )}
          {section === "sessions" && <Sessions />}
        </main>
      </div>
    </div>
  );
}

if ("serviceWorker" in navigator) {
  // Optional installation and offline start-up (W1): the worker caches static files only.
  navigator.serviceWorker.register("sw.js", { scope: "./" }).catch(() => undefined);
}

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}
