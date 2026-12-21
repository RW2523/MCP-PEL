// The operator console (P8). Every view is backed by an API the server authorizes on each call;
// the tabs shown are only a convenience, never the control. Numbers shown are the server's
// measurements, with the time they were taken.

import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import { ApiError, describe, get, post, setCsrf } from "./api";
import "./styles.css";

type Session = {
  user_id: string;
  tenant_id: string;
  roles: string[];
  csrf: string;
  allowed: string[];
};
type Status = {
  measured_at: string;
  host_memory: { total_mib: number; available_mib: number } | null;
  applications: { app_id: string; state: string; failures: number; updated_at: string | null }[];
  reservations: { kind: string; count: number; memory_mib: number }[];
  jobs_last_24h: Record<string, number>;
  releases_last_24h: number;
  refusals_last_24h: { outcome: string; reason: string; count: number }[];
};
type Job = {
  job_id: string;
  user_id: string;
  agent_id: string | null;
  capability: string;
  state: string;
  attempts: number;
  error_code: string | null;
  created_at: string | null;
};
type Approval = {
  approval_id: string;
  user_id: string;
  scope: unknown;
  requested_at: string | null;
  expires_at: string | null;
  decision: string | null;
  decided_by: string | null;
  pending: boolean;
  yours: boolean;
  used: boolean;
};
type AuditEvent = Record<string, string | null>;
type Audit = { chain_intact: boolean; chain_length: number; events: AuditEvent[] };

const TABS = [
  { key: "status", label: "Status", action: "console_status" },
  { key: "jobs", label: "Jobs", action: "console_jobs" },
  { key: "approvals", label: "Approvals", action: "console_approvals" },
  { key: "audit", label: "Audit", action: "console_audit" },
  { key: "playground", label: "Policy playground", action: "console_simulate" },
  { key: "registry", label: "People and devices", action: "console_registry" },
  { key: "system", label: "System", action: "console_system" },
] as const;
type TabKey = (typeof TABS)[number]["key"];

const when = (iso: string | null): string => (iso ? new Date(iso).toLocaleString() : "—");

function useLoad<T>(path: string): { data: T | null; error: string | null; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => {
    setError(null);
    get<T>(path).then(setData, (e: unknown) => setError(describe(e)));
  }, [path]);
  useEffect(reload, [reload]);
  return { data, error, reload };
}

function StatusView() {
  const { data, error, reload } = useLoad<Status>("api/v1/status");
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  const memory = data.host_memory;
  return (
    <section>
      <p className="muted">
        Measured {when(data.measured_at)}. <button onClick={reload}>Refresh</button>
      </p>
      <h2>Host memory</h2>
      {memory ? (
        <p>
          {Math.round(memory.available_mib / 1024)} GiB available of{" "}
          {Math.round(memory.total_mib / 1024)} GiB
        </p>
      ) : (
        <p>Not measurable on this host.</p>
      )}
      <h2>Applications</h2>
      <table>
        <thead>
          <tr><th>Application</th><th>State</th><th>Failures</th><th>Since</th></tr>
        </thead>
        <tbody>
          {data.applications.map((a) => (
            <tr key={a.app_id}>
              <td>{a.app_id}</td><td>{a.state}</td><td>{a.failures}</td><td>{when(a.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Memory reservations</h2>
      {data.reservations.length === 0 ? (
        <p>None active.</p>
      ) : (
        <ul>
          {data.reservations.map((r) => (
            <li key={r.kind}>
              {r.kind}: {r.count} holding {Math.round(r.memory_mib / 1024)} GiB
            </li>
          ))}
        </ul>
      )}
      <h2>Jobs in the last 24 hours</h2>
      <ul>
        {Object.entries(data.jobs_last_24h).map(([state, n]) => (
          <li key={state}>{state}: {n}</li>
        ))}
      </ul>
      <h2>Releases and refusals in the last 24 hours</h2>
      <p>Releases with a signed receipt: {data.releases_last_24h}</p>
      {data.refusals_last_24h.length === 0 ? <p className="muted">No refusals or errors.</p> : (
        <ul>
          {data.refusals_last_24h.map((r) => (
            <li key={`${r.outcome}-${r.reason}`}>{r.outcome} ({r.reason}): {r.count}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function JobsView() {
  const { data, error } = useLoad<{ jobs: Job[] }>("api/v1/jobs");
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  return (
    <section>
      <p className="muted">Metadata only: requests and results never leave the gateway.</p>
      <table>
        <thead>
          <tr><th>Job</th><th>Person</th><th>Capability</th><th>State</th><th>Attempts</th><th>Error</th><th>Created</th></tr>
        </thead>
        <tbody>
          {data.jobs.map((j) => (
            <tr key={j.job_id}>
              <td className="mono">{j.job_id.slice(0, 12)}…</td>
              <td>{j.user_id}{j.agent_id ? ` via ${j.agent_id}` : ""}</td>
              <td>{j.capability}</td><td>{j.state}</td><td>{j.attempts}</td>
              <td>{j.error_code ?? ""}</td><td>{when(j.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function ApprovalsView({ canDecide }: { canDecide: boolean }) {
  const { data, error, reload } = useLoad<{ approvals: Approval[] }>("api/v1/approvals");
  const [message, setMessage] = useState<string | null>(null);
  const decide = (id: string, decision: "approved" | "denied") => {
    setMessage(null);
    post(`api/v1/approvals/${encodeURIComponent(id)}/decision`, { decision }).then(
      () => { setMessage(`Request ${decision}.`); reload(); },
      (e: unknown) => setMessage(describe(e)),
    );
  };
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  return (
    <section>
      {message && <p role="status">{message}</p>}
      <table>
        <thead>
          <tr><th>Request</th><th>Person</th><th>Scope</th><th>Expires</th><th>Decision</th><th></th></tr>
        </thead>
        <tbody>
          {data.approvals.map((a) => (
            <tr key={a.approval_id} data-approval={a.approval_id}>
              <td className="mono">{a.approval_id.slice(0, 12)}…</td>
              <td>{a.user_id}</td>
              <td className="mono">{JSON.stringify(a.scope)}</td>
              <td>{when(a.expires_at)}</td>
              <td>{a.decision ? `${a.decision} by ${a.decided_by ?? "?"}` : a.pending ? "pending" : "expired"}</td>
              <td>
                {a.pending && canDecide && !a.yours && (
                  <>
                    <button onClick={() => decide(a.approval_id, "approved")}>Approve</button>{" "}
                    <button onClick={() => decide(a.approval_id, "denied")}>Deny</button>
                  </>
                )}
                {a.pending && a.yours && <span className="muted">your own request</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

type Registry = {
  people: { user_id: string; kind: string; active: boolean; roles: string[] }[];
  devices: { client_id: string; kind: string; enrolled: boolean; recipient_profile: string; revoked_at: string | null; yours: boolean }[];
  grants: { grant_id: string; user_id: string; client_id: string | null; purpose: string; issued_at: string; expires_at: string; revoked_at: string | null; live: boolean }[];
};

function RegistryView({ canRevoke }: { canRevoke: boolean }) {
  const { data, error, reload } = useLoad<Registry>("api/v1/registry");
  const [message, setMessage] = useState<string | null>(null);
  const revoke = (path: string, what: string) => {
    setMessage(null);
    post(path, {}).then(
      () => { setMessage(`${what} revoked.`); reload(); },
      (e: unknown) => setMessage(describe(e)),
    );
  };
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  return (
    <section>
      <p className="muted">Your tenant's registry. Operators can revoke access here; granting it is not done from the console.</p>
      {message && <p role="status">{message}</p>}
      <h2>Grants</h2>
      <table>
        <thead><tr><th>Grant</th><th>Person</th><th>Purpose</th><th>Expires</th><th>State</th><th></th></tr></thead>
        <tbody>
          {data.grants.map((g) => (
            <tr key={g.grant_id} data-grant={g.grant_id}>
              <td className="mono">{g.grant_id}</td><td>{g.user_id}</td><td>{g.purpose}</td>
              <td>{when(g.expires_at)}</td>
              <td>{g.live ? "active" : g.revoked_at ? "revoked" : "expired"}</td>
              <td>{g.live && canRevoke && (
                <button onClick={() => revoke(`api/v1/grants/${encodeURIComponent(g.grant_id)}/revoke`, "Grant")}>Revoke</button>
              )}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Devices and clients</h2>
      <table>
        <thead><tr><th>Client</th><th>Kind</th><th>Enrolled</th><th>Recipient</th><th>State</th><th></th></tr></thead>
        <tbody>
          {data.devices.map((d) => (
            <tr key={d.client_id} data-client={d.client_id}>
              <td className="mono">{d.client_id}</td><td>{d.kind}</td><td>{d.enrolled ? "yes" : "no"}</td>
              <td>{d.recipient_profile}</td><td>{d.revoked_at ? "revoked" : "active"}</td>
              <td>{!d.revoked_at && canRevoke && !d.yours && (
                <button onClick={() => revoke(`api/v1/devices/${encodeURIComponent(d.client_id)}/revoke`, "Device")}>Revoke</button>
              )}{d.yours && <span className="muted">this console</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>People</h2>
      <table>
        <thead><tr><th>Person</th><th>Kind</th><th>Active</th><th>Roles</th></tr></thead>
        <tbody>
          {data.people.map((p) => (
            <tr key={p.user_id}><td>{p.user_id}</td><td>{p.kind}</td><td>{p.active ? "yes" : "no"}</td><td>{p.roles.join(", ")}</td></tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

type Reading = { value: number | string | null; unit: string; source: string; available: boolean; note: string | null };
type SystemState = {
  measured_at: string;
  memory: Record<string, Reading>;
  gpu: Record<string, Reading>;
  gpu_processes: Record<string, Reading>;
  cpu: Record<string, Reading>;
  thermal: Record<string, Reading>;
  power: Record<string, Reading>;
  storage: Record<string, Reading>;
  containers: { name: string; state: string; health: string; status: string }[] | Reading;
  mcp_pel: { reserved_mib: number; apps: { app_id: string; state: string; failures: number }[] };
};
type SystemAlert = { rule: string; severity: string; message: string; value: number | string | null; threshold: number | null };

function show(r: Reading | undefined): string {
  if (!r) return "—";
  if (!r.available) return `unavailable (${r.note ?? "not reported"})`;
  return `${r.value}${r.unit ? ` ${r.unit}` : ""}`;
}

function ReadingTable({ title, readings }: { title: string; readings: Record<string, Reading> }) {
  return (
    <>
      <h2>{title}</h2>
      <table>
        <tbody>
          {Object.entries(readings).map(([name, r]) => (
            <tr key={name}><td>{name}</td><td>{show(r)}</td><td className="muted">{r.source}</td></tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

type OperatorCommand = {
  command_id: string; action: string; target: string | null; requested_by: string;
  requested_at: string; status: string; outcome: string | null; counts: Record<string, number> | null;
};

function SystemView({ canSeeAlerts, canOperate }: { canSeeAlerts: boolean; canOperate: boolean }) {
  const { data, error } = useLoad<SystemState>("api/v1/system");
  const commands = useLoad<{ commands: OperatorCommand[] }>("api/v1/commands");
  const [notice, setNotice] = useState<string | null>(null);
  const ask = (path: string, what: string) => {
    setNotice(null);
    post<{ command_id: string }>(path, {}).then(
      () => { setNotice(`${what}: requested. The gateway carries it out within a few seconds.`); commands.reload(); },
      (e: unknown) => setNotice(e instanceof ApiError && e.status === 409 ? `${what}: already requested.` : describe(e)),
    );
  };
  const [alerts, setAlerts] = useState<SystemAlert[] | null>(null);
  useEffect(() => {
    if (canSeeAlerts) get<{ alerts: SystemAlert[] }>("api/v1/alerts").then((b) => setAlerts(b.alerts), () => setAlerts(null));
  }, [canSeeAlerts]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  const containers = Array.isArray(data.containers) ? data.containers : [];
  return (
    <section>
      <p className="muted">Measured {when(data.measured_at)}. A value the Spark does not report is shown as unavailable, never estimated.</p>
      <h2>Alerts</h2>
      {alerts === null ? <p className="muted">Not shown.</p> : alerts.length === 0 ? <p>No active alerts.</p> : (
        <ul>{alerts.map((a, i) => <li key={i}><strong>{a.severity}</strong>: {a.message}</li>)}</ul>
      )}
      <ReadingTable title="Unified memory (CPU and GPU share it)" readings={data.memory} />
      <p>Reserved by MCP-PEL: {data.mcp_pel.reserved_mib} MiB</p>
      <ReadingTable title="GPU" readings={data.gpu} />
      <ReadingTable title="GPU processes" readings={data.gpu_processes} />
      <ReadingTable title="CPU" readings={data.cpu} />
      <ReadingTable title="Temperatures" readings={data.thermal} />
      <ReadingTable title="Power" readings={data.power} />
      <ReadingTable title="Storage (MiB)" readings={data.storage} />
      <h2>Containers</h2>
      <table><tbody>{containers.map((c) => <tr key={c.name}><td>{c.name}</td><td>{c.state}</td><td>{c.health}</td></tr>)}</tbody></table>
      <h2>Applications</h2>
      {notice && <p role="status">{notice}</p>}
      <table><tbody>{data.mcp_pel.apps.map((a) => (
        <tr key={a.app_id}><td>{a.app_id}</td><td>{a.state}</td><td>{a.failures} failures</td>
          <td>{canOperate && (a.state === "ready" || a.state === "unhealthy") && (
            <button onClick={() => ask(`api/v1/commands/unload_app/${encodeURIComponent(a.app_id)}`, `Unload ${a.app_id}`)}>Unload</button>
          )}</td></tr>
      ))}</tbody></table>
      <p className="muted">An application a job is using is never unloaded; the request is refused as busy.</p>
      {canOperate && <p><button onClick={() => ask("api/v1/commands/storage_cleanup", "Storage clean-up")}>Clean up storage now</button></p>}
      <h2>Recent requests</h2>
      {commands.data && commands.data.commands.length > 0 ? (
        <table><tbody>{commands.data.commands.map((c) => (
          <tr key={c.command_id}><td>{when(c.requested_at)}</td><td>{c.action}{c.target ? ` ${c.target}` : ""}</td>
            <td>{c.status}{c.outcome ? ` (${c.outcome})` : ""}</td>
            <td className="muted">{c.counts ? Object.entries(c.counts).map(([k, v]) => `${k} ${v}`).join(", ") : ""}</td></tr>
        ))}</tbody></table>
      ) : <p className="muted">None.</p>}
    </section>
  );
}

function AuditView() {
  const { data, error } = useLoad<Audit>("api/v1/audit");
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  return (
    <section>
      <p>
        Audit chain {data.chain_intact ? "verified intact" : "BROKEN"} ({data.chain_length} events).
        Showing your tenant's latest {data.events.length}.
      </p>
      <table>
        <thead>
          <tr><th>When</th><th>Who</th><th>Action</th><th>Outcome</th><th>Reason</th></tr>
        </thead>
        <tbody>
          {data.events.map((e, i) => (
            <tr key={i}>
              <td>{when(e.at ?? null)}</td><td>{e.user_id ?? "—"}</td>
              <td>{e.capability ?? e.action}</td><td>{e.outcome}</td><td>{e.reason ?? ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function PlaygroundView() {
  const [form, setForm] = useState({
    check: "allow_execution", capability: "compute_privately", roles: "financial_analyst",
    recipient_profile: "external_safe", device_enrolled: true, agent: false, sponsor_roles: "", purpose: "",
    resource: "", operation: "", release_format: "aggregate",
  });
  const [result, setResult] = useState<string | null>(null);
  const set = (key: string, value: string | boolean) => setForm({ ...form, [key]: value });
  const run = () => {
    const body: Record<string, unknown> = {
      check: form.check, capability: form.capability.trim(),
      roles: form.roles.split(",").map((r) => r.trim()).filter(Boolean),
      recipient_profile: form.recipient_profile, device_enrolled: form.device_enrolled,
      agent: form.agent,
    };
    if (form.agent) body.sponsor_roles = form.sponsor_roles.split(",").map((r) => r.trim()).filter(Boolean);
    if (form.purpose) body.purpose = form.purpose;
    if (form.resource) body.resource = form.resource;
    if (form.operation) body.operation = form.operation;
    if (form.check === "allow_release") body.release_format = form.release_format;
    post<{ allowed: boolean; reason: string; policy_id: string | null }>("api/v1/policy/simulate", body).then(
      (r) => setResult(`${r.allowed ? "ALLOWED" : "DENIED"} — ${r.reason}${r.policy_id ? ` (${r.policy_id})` : ""}`),
      (e: unknown) => setResult(describe(e)),
    );
  };
  return (
    <section>
      <p className="muted">Simulates a hypothetical request against the loaded policies. It never changes enforcement and stores nothing.</p>
      <div className="form">
        <label>Check
          <select value={form.check} onChange={(e) => set("check", e.target.value)}>
            {["allow_execution", "authorize_read", "allow_release", "allow_artifact_access", "authorize_effect"].map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label>Capability <input value={form.capability} onChange={(e) => set("capability", e.target.value)} /></label>
        <label>Roles (comma-separated) <input value={form.roles} onChange={(e) => set("roles", e.target.value)} /></label>
        <label>Recipient
          <select value={form.recipient_profile} onChange={(e) => set("recipient_profile", e.target.value)}>
            {["external_safe", "managed_viewer", "local_private"].map((c) => <option key={c}>{c}</option>)}
          </select>
        </label>
        <label>Purpose <input value={form.purpose} onChange={(e) => set("purpose", e.target.value)} /></label>
        <label>Resource <input value={form.resource} onChange={(e) => set("resource", e.target.value)} /></label>
        <label>Operation <input value={form.operation} onChange={(e) => set("operation", e.target.value)} /></label>
        <label><input type="checkbox" checked={form.device_enrolled} onChange={(e) => set("device_enrolled", e.target.checked)} /> Enrolled device</label>
        <label><input type="checkbox" checked={form.agent} onChange={(e) => set("agent", e.target.checked)} /> Through an agent</label>
        {form.agent && <label>Sponsor's roles (comma-separated) <input value={form.sponsor_roles} onChange={(e) => set("sponsor_roles", e.target.value)} /></label>}
        <button onClick={run}>Simulate</button>
      </div>
      {result && <p role="status" className="result">{result}</p>}
    </section>
  );
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [state, setState] = useState<"loading" | "signed_out" | "ready" | "error">("loading");
  const [tab, setTab] = useState<TabKey>("status");
  useEffect(() => {
    get<Session>("api/v1/session").then(
      (s) => { setCsrf(s.csrf); setSession(s); setState("ready"); },
      (e: unknown) => setState(e instanceof ApiError && e.status === 401 ? "signed_out" : "error"),
    );
  }, []);
  const signOut = () => post("auth/logout", {}).finally(() => { setCsrf(null); setSession(null); setState("signed_out"); });

  if (state === "loading") return <main><p>Loading…</p></main>;
  if (state === "error") return <main><p role="alert">The console server could not be reached.</p></main>;
  if (state === "signed_out" || !session)
    return (
      <main className="center">
        <h1>MCP-PEL console</h1>
        <p>Operators only. Sign in with your MCP-PEL account.</p>
        <a className="button" href="auth/login">Sign in</a>
      </main>
    );
  const tabs = TABS.filter((t) => session.allowed.includes(t.action));
  const current = tabs.find((t) => t.key === tab) ?? tabs[0];
  return (
    <main>
      <header>
        <h1>MCP-PEL console</h1>
        <span className="muted">{session.user_id} · {session.roles.join(", ") || "no roles"}</span>
        <button onClick={signOut}>Sign out</button>
      </header>
      {tabs.length === 0 ? (
        <p role="alert">Your account has no console permissions.</p>
      ) : (
        <>
          <nav>
            {tabs.map((t) => (
              <button key={t.key} aria-current={current?.key === t.key} onClick={() => setTab(t.key)}>{t.label}</button>
            ))}
          </nav>
          {current?.key === "status" && <StatusView />}
          {current?.key === "jobs" && <JobsView />}
          {current?.key === "approvals" && <ApprovalsView canDecide={session.allowed.includes("console_decide")} />}
          {current?.key === "registry" && <RegistryView canRevoke={session.allowed.includes("console_revoke")} />}
          {current?.key === "system" && <SystemView canSeeAlerts={session.allowed.includes("console_alerts")} canOperate={session.allowed.includes("console_operate")} />}
          {current?.key === "audit" && <AuditView />}
          {current?.key === "playground" && <PlaygroundView />}
        </>
      )}
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<StrictMode><App /></StrictMode>);
