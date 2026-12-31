// The managed viewer (P8): a person sees their own private artifacts. Raw content reaches this
// page only, never an MCP host. Images load straight from the content endpoint; text is fetched
// and rendered as text (React escapes it), never as HTML.
//
// Live camera (E4, ADR-0024): the person feeds sampled camera frames to one of their own live
// vision sessions. Frames go to this Spark only, are held in its memory until the model has seen
// them, and are never stored. Nothing is kept in the browser either.
//
// HR records (owner decision 2026-12-23): an HR administrator with an hr_case grant sees the
// synthetic HR records of their own tenant here, one department at a time. Each view is audited
// on the Spark; nothing is kept in the browser, and these records never reach an MCP host.

import { StrictMode, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

import { ApiError, type Asked, describe, get, postFrame, setCsrf, signOut } from "./api";
import { clock, useCountdown } from "./countdown";
import "./styles.css";

const PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation";
/** Shown as the text the Spark reads from them; the files themselves can only be downloaded. */
const DOCUMENTS: Record<string, string> = {
  "application/pdf": "PDF document",
  "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "Word document",
  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "Excel workbook",
};

const IMAGES = new Set(["image/png", "image/jpeg"]);

/** How a stored artifact is listed; a presentation is shown as its slides' text. */
function kindOf(mediaType: string): string {
  if (IMAGES.has(mediaType)) return "Image";
  if (mediaType === "video/mp4") return "Video";
  if (mediaType === "audio/wav") return "Sound";
  if (mediaType === PPTX) return "Presentation";
  return DOCUMENTS[mediaType] ?? "Text";
}

type Artifact = {
  artifact_id: string;
  media_type: string;
  size_bytes: number;
  label: string;
  created_at: string;
  expires_at: string;
};

function Content({ artifact }: { artifact: Artifact }) {
  const url = `api/artifacts/${encodeURIComponent(artifact.artifact_id)}/content`;
  const [text, setText] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [wrap, setWrap] = useState(true); // code and diffs: wrap, or keep lines and scroll sideways
  const [attempt, setAttempt] = useState(0);
  const kind = DOCUMENTS[artifact.media_type];
  useEffect(() => {
    setText(null);
    setError(null);
    if (IMAGES.has(artifact.media_type) || artifact.media_type === "video/mp4" || artifact.media_type === "audio/wav") return;
    let wanted = true; // reading a document takes a moment: another file may be chosen meanwhile
    fetch(url, { credentials: "same-origin", cache: "no-store" }).then(
      async (r) => {
        const body = await r.text();
        if (!wanted) return;
        if (r.ok) setText(body);
        else if (kind && r.status === 422) setError("The text of this file could not be read: it may be damaged or too large. You can still download it.");
        else if (kind && r.status === 503) setError("The Spark cannot read this file right now. Try again in a moment.");
        else setError(describe(new ApiError(r.status, "content")));
      },
    ).catch(() => { if (wanted) setError("The server could not be reached."); });
    return () => { wanted = false; };
  }, [url, artifact.media_type, kind, attempt]);
  const save = artifact.media_type === PPTX ? null : (
    <p>
      <a href={`${url}?download=1`} download>Download</a>
    </p>
  );
  if (error)
    return (
      <>
        <p role="alert">{error}</p>
        {kind && <p><button onClick={() => setAttempt((n) => n + 1)}>Try again</button></p>}
        {kind && save}
      </>
    );
  if (IMAGES.has(artifact.media_type))
    return (
      <>
        <img className="artifact" src={url} alt={`Artifact ${artifact.artifact_id}`} />
        {save}
      </>
    );
  if (artifact.media_type === "video/mp4")
    return (
      <>
        <video className="artifact" src={url} controls playsInline preload="metadata" aria-label={`Video ${artifact.artifact_id}`} />
        {save}
      </>
    );
  if (artifact.media_type === "audio/wav")
    return (
      <>
        <audio src={url} controls preload="metadata" aria-label={`Sound ${artifact.artifact_id}`} />
        {save}
      </>
    );
  return text === null ? <p role="status">{kind ? `Reading the ${kind}…` : "Loading…"}</p> : (
    <>
      {kind && (
        <>
          <h2>{kind}</h2>
          <p className="muted">The text of the file, read on this Spark. Layout, pictures and formulas are not shown: download the file to see them.</p>
        </>
      )}
      <p>
        <label><input type="checkbox" checked={wrap} onChange={(e) => setWrap(e.target.checked)} /> Wrap long lines</label>
      </p>
      <pre className={wrap ? "artifact" : "artifact nowrap"} aria-label="File content">{text}</pre>
      {save}
    </>
  );
}

type LiveSession = { session_id: string; focus: string; interval_seconds: number; seconds_left?: number | null };
type Observation = {
  seq: number;
  at: string;
  caption: string;
  objects: string[];
  has_visible_text: boolean;
  answer: string;
  latency_ms: number;
};
const MAX_WIDTH = 640;

function Camera({ session, secondsLeft, onEnded }: { session: LiveSession; secondsLeft: number | null | undefined; onEnded: (why: string) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const [on, setOn] = useState(false);
  const [sent, setSent] = useState(0);
  const [seen, setSeen] = useState<Observation[]>([]);
  const [error, setError] = useState<string | null>(null);
  const base = `api/vision/sessions/${encodeURIComponent(session.session_id)}`;

  const stop = useCallback(() => {
    stream.current?.getTracks().forEach((t) => t.stop());
    stream.current = null;
    if (video.current) video.current.srcObject = null;
    setOn(false);
  }, []);

  const start = async () => {
    setError(null);
    try {
      stream.current = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: MAX_WIDTH } }, audio: false });
      if (video.current) {
        video.current.srcObject = stream.current;
        await video.current.play();
      }
      setOn(true);
    } catch {
      setError("The camera could not be opened. Allow camera access for this page.");
    }
  };

  useEffect(() => stop, [stop]); // the camera is released when this panel goes away

  // ...and whenever this page is hidden: another app, a locked phone, another tab (ADR-0044).
  // The session keeps its time; the person can turn the camera on again.
  useEffect(() => {
    if (!on) return;
    const hidden = () => {
      if (document.visibilityState !== "hidden") return;
      stop();
      setError("The camera was turned off because you left this page. Start it again to continue.");
    };
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pagehide", stop);
    return () => { document.removeEventListener("visibilitychange", hidden); window.removeEventListener("pagehide", stop); };
  }, [on, stop]);

  const left = useCountdown(secondsLeft);

  useEffect(() => {
    if (!on) return;
    const canvas = document.createElement("canvas");
    let started = true; // the first frame follows the person's click; the rest are the page's own
    const timer = window.setInterval(() => {
      const v = video.current;
      if (!v || v.videoWidth === 0) return;
      const scale = Math.min(1, MAX_WIDTH / v.videoWidth);
      canvas.width = Math.round(v.videoWidth * scale);
      canvas.height = Math.round(v.videoHeight * scale);
      canvas.getContext("2d")?.drawImage(v, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(async (blob) => {
        if (!blob) return;
        const background = !started;
        started = false;
        const status = await postFrame(`${base}/frames`, blob, { background }).catch(() => 0);
        if (status === 202) setSent((n) => n + 1);
        else if (status === 404) { stop(); onEnded("The session has ended."); }
        else if (status === 401) { stop(); onEnded("Your session has ended. Sign in again."); }
      }, "image/jpeg", 0.8);
    }, Math.max(500, session.interval_seconds * 1000));
    return () => window.clearInterval(timer);
  }, [on, base, session.interval_seconds, stop, onEnded]);

  useEffect(() => {
    let last = 0;
    const timer = window.setInterval(() => {
      get<{ observations: Observation[] }>(`${base}/observations?since=${last}`, { background: true }).then(
        (r) => {
          if (r.observations.length === 0) return;
          last = r.observations[r.observations.length - 1]?.seq ?? last;
          setSeen((old) => [...r.observations.slice().reverse(), ...old].slice(0, 20));
        },
        (e: unknown) => { if (e instanceof ApiError && e.status === 404) { stop(); onEnded("The session has ended."); } },
      );
    }, 1000);
    return () => window.clearInterval(timer);
  }, [base, stop, onEnded]);

  return (
    <section aria-label="Live camera">
      <p role="status" aria-label="Camera state" className={on ? "indicator on" : "indicator"}>
        {on ? "● Camera on" : "Camera off"}
        {left !== null ? ` · ${clock(left)} left` : " · starting"}
      </p>
      <p className="muted">
        Frames go only to this Spark, every {session.interval_seconds} s, and are never stored.
        {session.focus && <> Question: <q>{session.focus}</q></>}
      </p>
      <video ref={video} className="artifact" muted playsInline aria-label="Camera preview" />
      <p>
        {on
          ? <button onClick={stop}>Stop camera</button>
          : <button onClick={start}>Start camera</button>}{" "}
        <span className="muted">{sent} frames sent</span>
      </p>
      {error && <p role="alert">{error}</p>}
      <ol className="list" aria-label="Observations">
        {seen.map((o) => (
          <li key={o.seq}>
            <strong>{o.caption}</strong>
            {o.answer && <><br />{o.answer}</>}
            <br /><span className="muted">{o.objects.join(", ")} · {o.latency_ms} ms</span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Vision() {
  const [sessions, setSessions] = useState<LiveSession[]>([]);
  const [chosen, setChosen] = useState<LiveSession | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const load = useCallback((asked: Asked) => {
    get<{ sessions: LiveSession[] }>("api/vision/sessions", asked).then(
      (r) => setSessions(r.sessions),
      (e: unknown) => setNote(describe(e)),
    );
  }, []);
  useEffect(() => {
    load({});
    const timer = window.setInterval(() => load({ background: true }), 5000);
    return () => window.clearInterval(timer);
  }, [load]);
  const ended = useCallback((why: string) => { setChosen(null); setNote(why); }, []);
  return (
    <div className="split">
      <ul className="list" aria-label="Live sessions">
        {sessions.length === 0 && (
          <li className="muted">No live session. Start one in the workspace's Live screen or ask your assistant (start_vision_session).</li>
        )}
        {sessions.map((s) => (
          <li key={s.session_id}>
            <button aria-current={chosen?.session_id === s.session_id} onClick={() => { setNote(null); setChosen(s); }}>
              {s.focus || "Describe what the camera sees"}
              <br /><span className="muted mono">{s.session_id.slice(0, 16)}…</span>
            </button>
          </li>
        ))}
      </ul>
      <div className="pane">
        {note && <p role="status">{note}</p>}
        {chosen ? (
          <Camera key={chosen.session_id} session={chosen} onEnded={ended}
            secondsLeft={sessions.find((s) => s.session_id === chosen.session_id)?.seconds_left ?? chosen.seconds_left} />
        ) : <p className="muted">Choose a session.</p>}
      </div>
    </div>
  );
}

type HrRecord = { employee_id: string; full_name: string; department: string; salary_usd: number;
  hire_year: number };

function HrRecords() {
  const [departments, setDepartments] = useState<{ department: string; people: number }[]>([]);
  const [chosen, setChosen] = useState<string | null>(null);
  const [records, setRecords] = useState<HrRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    get<{ departments: { department: string; people: number }[] }>("api/hr/departments").then(
      (d) => setDepartments(d.departments), (e: unknown) => setError(describe(e)));
  }, []);
  const open = (department: string) => {
    setChosen(department);
    setRecords(null);
    get<{ records: HrRecord[] }>(`api/hr/records/${encodeURIComponent(department)}`).then(
      (r) => setRecords(r.records), (e: unknown) => setError(describe(e)));
  };
  return (
    <section>
      <p className="muted">Individual records, shown to you under your HR case grant. Every view is recorded in the audit log. Nothing here is sent to an AI host.</p>
      {error && <p role="alert">{error}</p>}
      <nav aria-label="Departments">
        {departments.map((d) => (
          <button key={d.department} aria-current={chosen === d.department} onClick={() => open(d.department)}>
            {d.department} ({d.people})
          </button>
        ))}
      </nav>
      {chosen && records === null && <p>Loading…</p>}
      {records && (
        <table>
          <thead><tr><th>Employee</th><th>Name</th><th>Department</th><th>Salary (USD)</th><th>Hired</th></tr></thead>
          <tbody>{records.map((r) => (
            <tr key={r.employee_id}><td className="mono">{r.employee_id}</td><td>{r.full_name}</td><td>{r.department}</td>
              <td>{r.salary_usd.toLocaleString()}</td><td>{r.hire_year}</td></tr>
          ))}</tbody>
        </table>
      )}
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
  const [state, setState] = useState<"loading" | "signed_out" | "ready" | "error" | "leaving" | "unconfirmed">("loading");
  const [user, setUser] = useState("");
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [chosen, setChosen] = useState<Artifact | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState(window.location.hash === "#vision" ? "vision" : "files");
  const [hr, setHr] = useState(false);
  useEffect(() => {
    get<{ user_id: string; csrf: string; hr_records?: boolean }>("api/session").then(
      (s) => {
        setCsrf(s.csrf);
        setUser(s.user_id);
        setHr(s.hr_records === true);
        setState("ready");
        get<{ artifacts: Artifact[] }>("api/artifacts").then(
          (a) => setArtifacts(a.artifacts),
          (e: unknown) => setError(describe(e)),
        );
      },
      (e: unknown) => setState(e instanceof ApiError && e.status === 401 ? "signed_out" : "error"),
    );
  }, []);
  // What was on the screen goes at once; "signed out" is said only when the Spark confirmed it.
  const leave = () => {
    setUser(""); setArtifacts([]); setChosen(null); setHr(false); setError(null);
    setState("leaving");
    void signOut().then((done) => setState(done ? "signed_out" : "unconfirmed"));
  };

  if (state === "leaving" || state === "unconfirmed") return <LeavingPage state={state} onRetry={leave} />;
  if (state === "loading") return <main><p>Loading…</p></main>;
  if (state === "error") return <main><p role="alert">The viewer could not be reached.</p></main>;
  if (state === "signed_out")
    return (
      <main className="center">
        <h1>Your private files</h1>
        <p>Sign in to see the images and text you stored on this Spark.</p>
        <a className="button" href="auth/login">Sign in</a>
      </main>
    );
  return (
    <main>
      <header>
        <h1>Your private files</h1>
        <span className="muted">{user}</span>
        <button onClick={leave}>Sign out</button>
      </header>
      <nav aria-label="Sections">
        <button aria-current={tab === "files"} onClick={() => { setTab("files"); window.location.hash = ""; }}>Files</button>{" "}
        <button aria-current={tab === "vision"} onClick={() => { setTab("vision"); window.location.hash = "vision"; }}>Live camera</button>
        {hr && <>{" "}<button aria-current={tab === "hr"} onClick={() => { setTab("hr"); window.location.hash = ""; }}>HR records</button></>}
      </nav>
      {tab === "hr" && hr ? <HrRecords /> : tab === "vision" ? <Vision /> : <>
      {error && <p role="alert">{error}</p>}
      <div className="split">
        <ul className="list">
          {artifacts.length === 0 && <li className="muted">Nothing stored yet.</li>}
          {artifacts.map((a) => (
            <li key={a.artifact_id}>
              <button aria-current={chosen?.artifact_id === a.artifact_id} onClick={() => setChosen(a)}>
                {kindOf(a.media_type)} · {Math.ceil(a.size_bytes / 1024)} KB · {a.label}
                <br /><span className="muted mono">{a.artifact_id.slice(0, 16)}…</span>
              </button>
            </li>
          ))}
        </ul>
        <div className="pane">{chosen ? <Content artifact={chosen} /> : <p className="muted">Choose a file.</p>}</div>
      </div>
      </>}
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<StrictMode><App /></StrictMode>);
