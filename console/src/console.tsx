// The operator console (P8). Every view is backed by an API the server authorizes on each call;
// the tabs shown are only a convenience, never the control. Numbers shown are the server's
// measurements, with the time they were taken.

import { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import { ApiError, describe, get, post, setCsrf, signOut } from "./api";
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
  { key: "orchestration", label: "Orchestration", action: "console_system" },
  { key: "catalog", label: "Catalog", action: "console_status" },
  { key: "security", label: "Security", action: "console_alerts" },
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
      {canOperate && <p><button className="danger" onClick={() => {
        if (window.confirm("Emergency stop: cancel every job and stop every MCP-PEL model application now? Only the owner can lift it, with pelctl resume.")) ask("api/v1/commands/emergency_stop", "Emergency stop");
      }}>Emergency stop</button> <span className="muted">Cancels all work and stops MCP-PEL's models. Only the owner lifts it (pelctl resume).</span></p>}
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

type Unavailable = { available: false; note?: string };
type Orchestrator = {
  mode: "standalone" | "k3s";
  docker: { available: boolean; version?: string };
  k3s?: { available: boolean; version?: string; ready?: boolean; note?: string };
  apps: Record<string, "docker" | "k3s">;
};
type WorkerRow = {
  name: string; pool: string | null; state: string; last_seen: string | null; jobs_done: number;
  jobs_failed: number; restarts: number; busy_seconds: number; utilization: number | null;
};
type PoolRow = { pool: string; queued: number; running: number; succeeded_last_hour: number; failed_last_hour: number };
type ContainerRow = { name: string; runtime: string; state?: string; phase?: string; status?: string; ready?: boolean; restarts?: number };
type NodeRow = { name: string; kind: string; ready: boolean; allocatable?: Record<string, string | null> };
type Workload = { app_id: string; runs_in: string; lifecycle_state: string; failures: number; deployment?: { replicas: number; ready: number } };
const listOf = <T,>(value: T[] | Unavailable | undefined): T[] => (Array.isArray(value) ? value : []);
const noteOf = (value: unknown): string | null =>
  value && !Array.isArray(value) && typeof value === "object" && "note" in value ? String((value as Unavailable).note ?? "unavailable") : null;

// Orchestration (E6, ADR-0028): where applications run, the job workers, MCP-PEL's own
// containers. Scale, drain and restart are requests the gateway carries out between jobs.
function OrchestrationView({ canOperate }: { canOperate: boolean }) {
  const status = useLoad<Orchestrator>("api/v1/orchestrator");
  const nodes = useLoad<{ nodes: NodeRow[] }>("api/v1/orchestrator/nodes");
  const metrics = useLoad<{ workers: WorkerRow[]; pools: PoolRow[]; containers: { name: string; cpu: string; memory: string; pids: string }[] | Unavailable; budgets?: { resource: string; kind: string; mechanism: string; scope: string }[] }>("api/v1/orchestrator/metrics");
  const containers = useLoad<{ docker: ContainerRow[] | Unavailable; k3s?: ContainerRow[] | Unavailable }>("api/v1/orchestrator/containers");
  const workloads = useLoad<{ workloads: Workload[] }>("api/v1/orchestrator/workloads");
  const [notice, setNotice] = useState<string | null>(null);
  const ask = (path: string, what: string) => {
    setNotice(null);
    post<{ command_id: string }>(path, {}).then(
      () => setNotice(`${what}: requested. The gateway carries it out between jobs.`),
      (e: unknown) => setNotice(e instanceof ApiError && e.status === 409 ? `${what}: already requested.` : describe(e)),
    );
  };
  const refresh = () => { status.reload(); nodes.reload(); metrics.reload(); containers.reload(); workloads.reload(); };
  if (status.error) return <p role="alert">{status.error}</p>;
  if (!status.data) return <p>Loading…</p>;
  const s = status.data;
  const workers = metrics.data?.workers ?? [];
  const pools = Array.from(new Set(workers.map((w) => w.pool).filter((p): p is string => !!p)));
  return (
    <section>
      <p className="muted"><button onClick={refresh}>Refresh</button></p>
      <h2>Mode</h2>
      <p>
        {s.mode === "k3s" ? "Orchestrated (K3s)" : "Standalone (Docker)"} · Docker {s.docker.available ? s.docker.version : "unavailable"}
        {s.k3s && <> · K3s {s.k3s.available ? `${s.k3s.version}, ${s.k3s.ready ? "ready" : "not ready"}` : s.k3s.note}</>}
      </p>
      <h2>Applications</h2>
      <table><tbody>{(workloads.data?.workloads ?? []).map((w) => (
        <tr key={w.app_id}><td>{w.app_id}</td><td>runs in {w.runs_in}</td><td>{w.lifecycle_state}</td>
          <td>{w.deployment ? `${w.deployment.ready}/${w.deployment.replicas} ready` : ""}</td><td>{w.failures} failures</td></tr>
      ))}</tbody></table>
      <h2>Nodes</h2>
      <table><tbody>{(nodes.data?.nodes ?? []).map((n) => (
        <tr key={n.name}><td>{n.name}</td><td>{n.kind}</td><td>{n.ready ? "ready" : "not ready"}</td>
          <td className="muted">{n.allocatable ? Object.entries(n.allocatable).map(([k, v]) => `${k} ${v ?? "?"}`).join(", ") : ""}</td></tr>
      ))}</tbody></table>
      <h2>Job workers</h2>
      {notice && <p role="status">{notice}</p>}
      <table>
        <thead><tr><th>Worker</th><th>Pool</th><th>State</th><th>Done</th><th>Failed</th><th>Restarts</th><th>Busy</th><th></th></tr></thead>
        <tbody>{workers.map((w) => (
          <tr key={w.name}><td>{w.name}</td><td>{w.pool ?? "—"}</td><td>{w.state}</td><td>{w.jobs_done}</td><td>{w.jobs_failed}</td>
            <td>{w.restarts}</td><td>{w.utilization === null ? "—" : `${Math.round(w.utilization * 100)} %`}</td>
            <td>{canOperate && <>
              <button onClick={() => ask(`api/v1/commands/drain_worker/${encodeURIComponent(w.name)}`, `Drain ${w.name}`)}>Drain</button>{" "}
              <button onClick={() => ask(`api/v1/commands/restart_worker/${encodeURIComponent(w.name)}`, `Restart ${w.name}`)}>Restart</button>
            </>}</td></tr>
        ))}</tbody>
      </table>
      {canOperate && pools.length > 0 && (
        <p>Workers claiming jobs:{" "}
          {pools.map((pool) => {
            const size = workers.filter((w) => w.pool === pool).length;
            const claiming = workers.filter((w) => w.pool === pool && w.state !== "draining").length;
            return (
              <label key={pool}>{pool}{" "}
                <select defaultValue={claiming} onChange={(e) => ask(`api/v1/commands/scale_workers/${encodeURIComponent(pool)}/${e.target.value}`, `Scale ${pool} to ${e.target.value}`)}>
                  {Array.from({ length: size + 1 }, (_, n) => <option key={n} value={n}>{n}</option>)}
                </select>{" "}
              </label>
            );
          })}
        </p>
      )}
      <p className="muted">The pool file's worker count is the ceiling. A running job is never cut short; a restart also ends a drain.</p>
      <h2>Pools (last hour)</h2>
      <table><tbody>{(metrics.data?.pools ?? []).map((p) => (
        <tr key={p.pool}><td>{p.pool}</td><td>{p.queued} queued</td><td>{p.running} running</td>
          <td>{p.succeeded_last_hour} succeeded</td><td>{p.failed_last_hour} failed</td></tr>
      ))}</tbody></table>
      <h2>Containers</h2>
      <table><tbody>
        {[...listOf(containers.data?.docker), ...listOf(containers.data?.k3s)].map((c) => (
          <tr key={`${c.runtime}-${c.name}`}><td>{c.name}</td><td>{c.runtime}</td><td>{c.state ?? c.phase}</td>
            <td className="muted">{c.status ?? (c.ready === undefined ? "" : `${c.ready ? "ready" : "not ready"}, ${c.restarts ?? 0} restarts`)}</td></tr>
        ))}
      </tbody></table>
      {noteOf(containers.data?.k3s) && <p className="muted">K3s: {noteOf(containers.data?.k3s)}</p>}
      <h2>Resource budgets</h2>
      <p className="muted">hard: the kernel or runtime enforces it · admission: refused or queued before it starts · scheduling: when work runs · estimate: advice only.</p>
      <table><tbody>{(metrics.data?.budgets ?? []).map((b, i) => (
        <tr key={i}><td>{b.resource}</td><td><strong>{b.kind}</strong></td><td>{b.mechanism}</td><td className="muted">{b.scope}</td></tr>
      ))}</tbody></table>
      <h2>Container use (Docker, measured now)</h2>
      <table><tbody>{listOf(metrics.data?.containers).map((c) => (
        <tr key={c.name}><td>{c.name}</td><td>CPU {c.cpu}</td><td>{c.memory}</td><td>{c.pids} processes</td></tr>
      ))}</tbody></table>
      {noteOf(metrics.data?.containers) && <p className="muted">{noteOf(metrics.data?.containers)}</p>}
    </section>
  );
}

type CatalogTool = { name: string; version: string; group: string; enabled_by: string; kind: string;
  open_world: boolean; description: string; output_label: string };
type Catalog = {
  tools: CatalogTool[];
  workflows: { id: string; version: number; description: string; steps: string[]; max_parallel: number;
    standing_approval_days: number }[];
  agents: { key: string; description: string; tools: string[]; max_turns: number; max_seconds: number;
    coding: boolean; compute_memory_mib: number }[];
  labels: Record<string, string>;
  sandbox: { agent_sandbox: string; isolate_adapter_steps: boolean;
    step_limits: Record<string, Record<string, number>> };
  settings: Record<string, string | number | boolean | null>;
  benchmarks: { run: string; report: string; model_id: string; metrics: Record<string, number> }[];
};
const BENCH_SHOWN = ["trials", "valid_output_rate", "plan_security_pass_rate", "raw_unsafe_rate",
  "action_correct_rate", "overall_completion_rate", "schema_valid_rate", "task_correct_rate",
  "injection_resisted_rate", "latency_p50_s", "latency_p95_s"];

// Read-only definitions: what the code offers and how it is limited (R35). No data.
function CatalogView() {
  const { data, error } = useLoad<Catalog>("api/v1/catalog");
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  return (
    <section>
      <h2>Tools ({data.tools.length})</h2>
      <p className="muted">Every tool is authorized on each call. "Open world" is a hint for hosts; what may leave is decided by the egress allowlist and approvals.</p>
      <table>
        <thead><tr><th>Tool</th><th>Group</th><th>Kind</th><th>Output label</th><th>Enabled by</th></tr></thead>
        <tbody>{data.tools.map((t) => (
          <tr key={t.name} title={t.description}><td>{t.name}{t.open_world ? " (open world)" : ""}</td><td>{t.group}</td>
            <td>{t.kind}</td><td>{t.output_label}</td><td className="muted">{t.enabled_by}</td></tr>
        ))}</tbody>
      </table>
      <h2>Workflows</h2>
      <table>
        <thead><tr><th>Template</th><th>Steps</th><th>Parallel</th><th>Standing approval</th></tr></thead>
        <tbody>{data.workflows.map((w) => (
          <tr key={w.id} title={w.description}><td>{w.id} v{w.version}</td><td>{w.steps.join(" → ")}</td>
            <td>{w.max_parallel}</td><td>{w.standing_approval_days ? `${w.standing_approval_days} days` : "none"}</td></tr>
        ))}</tbody>
      </table>
      <h2>Agent profiles</h2>
      <table>
        <thead><tr><th>Profile</th><th>Tools</th><th>Turns</th><th>Seconds</th><th>Compute memory</th></tr></thead>
        <tbody>{data.agents.map((a) => (
          <tr key={a.key} title={a.description}><td>{a.key}{a.coding ? " (coder)" : ""}</td><td>{a.tools.join(", ")}</td>
            <td>{a.max_turns}</td><td>{a.max_seconds}</td><td>{a.compute_memory_mib} MiB</td></tr>
        ))}</tbody>
      </table>
      <h2>Data labels</h2>
      <table><tbody>{Object.entries(data.labels).map(([k, v]) => <tr key={k}><td>{k}</td><td>{v}</td></tr>)}</tbody></table>
      <h2>Sandboxes</h2>
      <p>Agent computation: <strong>{data.sandbox.agent_sandbox}</strong>. Model, document and image steps run in a confined process each: <strong>{data.sandbox.isolate_adapter_steps ? "on" : "off"}</strong>.</p>
      <table>
        <thead><tr><th>Application</th><th>Memory MiB</th><th>CPU s</th><th>CPU %</th><th>Processes</th><th>Timeout s</th></tr></thead>
        <tbody>{Object.entries(data.sandbox.step_limits).map(([app, l]) => (
          <tr key={app}><td>{app}</td><td>{l.memory_mib}</td><td>{l.cpu_seconds}</td><td>{l.cpu_quota_percent}</td>
            <td>{l.max_tasks}</td><td>{l.timeout_seconds}</td></tr>
        ))}</tbody>
      </table>
      <h2>Settings</h2>
      <table><tbody>{Object.entries(data.settings).map(([k, v]) => <tr key={k}><td>{k}</td><td>{String(v)}</td></tr>)}</tbody></table>
      <h2>Benchmarks (PEL-Bench)</h2>
      {data.benchmarks.length === 0 ? <p className="muted">No reports on this Spark.</p> : (
        <table>
          <thead><tr><th>Run</th><th>Model</th><th>Results</th></tr></thead>
          <tbody>{data.benchmarks.map((b) => {
            const keys = BENCH_SHOWN.filter((m) => m in b.metrics);
            const shown = keys.length > 0 ? keys : Object.keys(b.metrics).slice(0, 8);
            return (
              <tr key={b.run} title={b.report}><td>{b.run}</td><td>{b.model_id}</td>
                <td>{shown.map((m) => `${m.replaceAll("_", " ")} ${b.metrics[m]}`).join(" · ")}</td></tr>
            );
          })}</tbody>
        </table>
      )}
    </section>
  );
}

type Incident = { id: string; at: string; kind: string; capability: string | null; job_id: string | null;
  tenant_id: string | null; reason: string; quarantined: boolean };

// Severe violations (blueprint threat model): codes only; a job named here was quarantined.
function SecurityView() {
  const { data, error } = useLoad<{ incidents: Incident[] }>("api/v1/incidents");
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Loading…</p>;
  return (
    <section>
      <p className="muted">A severe violation fails closed. Its job, if any, is quarantined: no result, and its files are withheld from everyone.</p>
      {data.incidents.length === 0 ? <p>No severe violations recorded.</p> : (
        <table>
          <thead><tr><th>When</th><th>Kind</th><th>Reason</th><th>Tool</th><th>Job</th><th>Quarantined</th></tr></thead>
          <tbody>{data.incidents.map((i) => (
            <tr key={i.id}><td>{when(i.at)}</td><td>{i.kind}</td><td>{i.reason}</td><td>{i.capability ?? "—"}</td>
              <td>{i.job_id ?? "—"}</td><td>{i.quarantined ? "yes" : "no"}</td></tr>
          ))}</tbody>
        </table>
      )}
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

/** Signing out, or a sign-out nobody confirmed: private content is gone from the page either way. */
function LeavingPage({ state, onRetry }: { state: "leaving" | "unconfirmed"; onRetry: () => void }) {
  if (state === "leaving") return <main><p role="status">Signing out…</p></main>;
  return (
    <main className="center">
      <h1>Sign-out not confirmed</h1>
      <p role="alert">The Spark did not confirm that you are signed out. Your session may still be open there. This page has cleared what it showed.</p>
      <p><button onClick={onRetry}>Try again</button></p>
      <p className="muted">If it keeps failing, close this browser. A session nobody uses ends by itself after 15 minutes.</p>
    </main>
  );
}

function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [state, setState] = useState<"loading" | "signed_out" | "ready" | "error" | "leaving" | "unconfirmed">("loading");
  const [tab, setTab] = useState<TabKey>("status");
  useEffect(() => {
    get<Session>("api/v1/session").then(
      (s) => { setCsrf(s.csrf); setSession(s); setState("ready"); },
      (e: unknown) => setState(e instanceof ApiError && e.status === 401 ? "signed_out" : "error"),
    );
  }, []);
  // What was on the screen goes at once; "signed out" is said only when the Spark confirmed it.
  const leave = () => {
    setSession(null);
    setState("leaving");
    void signOut().then((done) => setState(done ? "signed_out" : "unconfirmed"));
  };

  if (state === "leaving" || state === "unconfirmed") return <LeavingPage state={state} onRetry={leave} />;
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
    <main className="console">
      <header>
        <h1>{current?.label ?? "MCP-PEL console"}</h1>
        <span className="muted">{session.user_id} · {session.roles.join(", ") || "no roles"}</span>
        <button onClick={leave}>Sign out</button>
      </header>
      {tabs.length === 0 ? (
        <p role="alert">Your account has no console permissions.</p>
      ) : (
        <>
          <div className="rail">
            <p className="brand">MCP-PEL<small>Operator console</small></p>
            <nav aria-label="Console">
              {tabs.map((t) => (
                <button key={t.key} aria-current={current?.key === t.key} onClick={() => setTab(t.key)}>{t.label}</button>
              ))}
            </nav>
          </div>
          {current?.key === "status" && <StatusView />}
          {current?.key === "jobs" && <JobsView />}
          {current?.key === "approvals" && <ApprovalsView canDecide={session.allowed.includes("console_decide")} />}
          {current?.key === "registry" && <RegistryView canRevoke={session.allowed.includes("console_revoke")} />}
          {current?.key === "system" && <SystemView canSeeAlerts={session.allowed.includes("console_alerts")} canOperate={session.allowed.includes("console_operate")} />}
          {current?.key === "orchestration" && <OrchestrationView canOperate={session.allowed.includes("console_operate")} />}
          {current?.key === "audit" && <AuditView />}
          {current?.key === "catalog" && <CatalogView />}
          {current?.key === "security" && <SecurityView />}
          {current?.key === "playground" && <PlaygroundView />}
        </>
      )}
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<StrictMode><App /></StrictMode>);
