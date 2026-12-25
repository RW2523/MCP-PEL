// The private AI workspace (W1, ADR-0035). A person's own screen onto this Spark: what they may
// use, the models behind it, their preferences, their sessions. Every answer comes from the
// workspace API, which asks the gateway under the same policies as an MCP host; nothing here
// decides who may do what. Nothing is stored in the browser except the app's own static files,
// which the service worker keeps for offline start-up (never an API answer).

import { StrictMode, useCallback, useEffect, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { createRoot } from "react-dom/client";

import {
  ApiError,
  api,
  describe,
  setCsrf,
  type Backend,
  type BrowserSession,
  type MemoryItem,
  type Model,
  type Preferences,
  type Session,
  type Status,
  type Tool,
} from "./api";
import { Chat } from "./chat";
import { Automation } from "./automation";
import { Knowledge } from "./knowledge";
import "./workspace.css";

type Section = "home" | "chat" | "knowledge" | "automation" | "tools" | "models" | "settings" | "sessions";
const TITLES: Record<Section, string> = {
  home: "Home",
  chat: "Chat",
  knowledge: "Knowledge",
  automation: "Automation",
  tools: "Tools",
  models: "Models",
  settings: "Settings",
  sessions: "Sessions",
};
const DEFAULTS: Preferences = { theme: "system", text_preference: "quality", reduce_motion: false, memory_enabled: false };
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

function Home({ session, status, tools, connection }: { session: Session; status: Status | null; tools: Tool[] | null; connection: Connection }) {
  const writes = tools?.filter((t) => t.kind === "write").length ?? 0;
  return (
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
          <dt className="text-slate-500 dark:text-slate-400">Tools you may use</dt>
          <dd>{tools === null ? "…" : `${tools.length} (${writes} that change something)`}</dd>
          <dt className="text-slate-500 dark:text-slate-400">Device</dt>
          <dd className="break-all">{session.device_id} {session.device_enrolled ? <Badge tone="green">enrolled</Badge> : <Badge tone="red">not enrolled</Badge>}</dd>
        </dl>
      </Card>
      {status?.emergency_stop && (
        <div className="lg:col-span-2">
          <Notice tone="red">The owner has stopped all work on this Spark. Only status questions are answered until it is lifted.</Notice>
        </div>
      )}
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
                  <code className="text-sm font-semibold">{t.name}</code>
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

function Settings({ preferences, onSaved, memoryAllowed }: { preferences: Preferences; onSaved: (p: Preferences) => void; memoryAllowed: boolean }) {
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

function SignIn({ reason }: { reason: string | null }) {
  return (
    <main className="mx-auto flex min-h-screen max-w-md flex-col justify-center gap-4 p-6">
      <h1 className="text-2xl font-semibold">MCP-PEL Workspace</h1>
      <p className="text-sm text-slate-600 dark:text-slate-300">Your private AI workspace on this DGX Spark. Sign in with your MCP-PEL account.</p>
      {reason && <Notice>{reason}</Notice>}
      <a href="auth/login" className="rounded-xl bg-indigo-600 px-4 py-3 text-center font-medium text-white hover:bg-indigo-500">
        Sign in
      </a>
    </main>
  );
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [gate, setGate] = useState<"loading" | "signin" | "forbidden" | "offline" | "ready">("loading");
  const [status, setStatus] = useState<Status | null>(null);
  const [connection, setConnection] = useState<Connection>("checking");
  const [tools, setTools] = useState<Tool[] | null>(null);
  const [toolsError, setToolsError] = useState<string | null>(null);
  const [preferences, setPreferences] = useState<Preferences>(DEFAULTS);
  const [section, setSection] = useState<Section>("home");
  const toolNames = useMemo(() => new Set((tools ?? []).map((t) => t.name)), [tools]);

  const start = useCallback(() => {
    api.get<Session>("session").then(
      (s) => {
        setCsrf(s.csrf);
        setSession(s);
        setSection(sectionFromHash(s.sections));
        setGate("ready");
        api.get<Preferences>("preferences").then((p) => {
          setPreferences(p);
          applyPreferences(p);
        }, () => undefined);
        api.get<{ tools: Tool[] }>("capabilities").then((r) => setTools(r.tools), (e: unknown) => setToolsError(describe(e)));
      },
      (e: unknown) => {
        if (e instanceof ApiError && e.status === 403) setGate("forbidden");
        else if (e instanceof ApiError && e.status === 0) setGate("offline");
        else setGate("signin");
      },
    );
  }, []);
  useEffect(start, [start]);
  useEffect(() => {
    applyPreferences(preferences);
  }, [preferences]);

  // Connection status: the server's own answer, every 20 seconds and when the network returns.
  useEffect(() => {
    if (gate !== "ready") return;
    const check = () => {
      setConnection((c) => (c === "offline" ? "checking" : c));
      api.get<Status>("status").then(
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
    const onHash = () => session && setSection(sectionFromHash(session.sections));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [session]);

  if (gate === "loading") return <p className="p-6">Loading…</p>;
  if (gate === "signin") return <SignIn reason={null} />;
  if (gate === "offline") return <SignIn reason="The Spark cannot be reached. You are offline or the gateway is stopped." />;
  if (gate === "forbidden")
    return <SignIn reason="The workspace is not available for your account or this device." />;
  if (session === null) return null;

  const signOut = () => api.signOut().finally(() => setGate("signin"));
  const nav = session.sections.filter((s): s is Section => s in TITLES);
  return (
    <div className="min-h-screen md:flex">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2 dark:focus:bg-slate-900">
        Skip to content
      </a>
      <nav aria-label="Workspace" className="fixed inset-x-0 bottom-0 z-40 border-t border-slate-200 bg-white/95 backdrop-blur md:static md:w-56 md:border-r md:border-t-0 md:bg-transparent dark:border-slate-800 dark:bg-slate-950/95">
        <p className="hidden px-5 pt-6 pb-4 text-lg font-semibold md:block">MCP-PEL</p>
        <ul className="flex justify-around overflow-x-auto md:block md:space-y-1 md:overflow-visible md:px-3">
          {nav.map((s) => (
            <li key={s}>
              <a
                href={`#/${s}`}
                aria-current={section === s ? "page" : undefined}
                className={`block shrink-0 whitespace-nowrap rounded-xl px-2.5 py-3 text-center text-sm md:px-3 md:py-2 md:text-left ${section === s ? "bg-indigo-50 font-semibold text-indigo-900 dark:bg-indigo-950 dark:text-indigo-100" : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-900"}`}
              >
                {TITLES[s]}
              </a>
            </li>
          ))}
        </ul>
      </nav>
      <div className="flex-1 pb-24 md:pb-0">
        <header className="flex items-center justify-between gap-3 border-b border-slate-200 px-4 py-3 sm:px-6 dark:border-slate-800">
          <h1 className="text-lg font-semibold">{TITLES[section]}</h1>
          <div className="flex items-center gap-3">
            <span aria-live="polite"><ConnectionPill connection={connection} status={status} /></span>
            <button type="button" onClick={signOut} className="rounded-lg border border-slate-300 px-3 py-1 text-sm dark:border-slate-700">
              Sign out
            </button>
          </div>
        </header>
        <main id="main" className={`mx-auto space-y-4 p-4 sm:p-6 ${section === "chat" ? "max-w-6xl" : "max-w-5xl"}`}>
          {connection === "offline" && <Notice>Offline: showing what was last loaded. Changes need a connection.</Notice>}
          {section === "home" && <Home session={session} status={status} tools={tools} connection={connection} />}
          {section === "tools" && <Tools tools={tools} error={toolsError} />}
          {section === "models" && <Models />}
          {section === "chat" && <Chat preference={preferences.text_preference} />}
          {section === "knowledge" && <Knowledge tools={toolNames} />}
          {section === "automation" && tools !== null && <Automation tools={toolNames} />}
          {section === "settings" && (
            <>
              <Settings preferences={preferences} onSaved={setPreferences} memoryAllowed={session.memory_allowed} />
              {session.memory_allowed && <Memory />}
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
