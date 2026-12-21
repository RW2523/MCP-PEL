// The managed viewer (P8): a person sees their own private artifacts. Raw content reaches this
// page only, never an MCP host. Images load straight from the content endpoint; text is fetched
// and rendered as text (React escapes it), never as HTML.

import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";

import { ApiError, describe, get, post, setCsrf } from "./api";
import "./styles.css";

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
  useEffect(() => {
    setText(null);
    setError(null);
    if (artifact.media_type === "image/png") return;
    fetch(url, { credentials: "same-origin", cache: "no-store" }).then(
      async (r) => (r.ok ? setText(await r.text()) : setError(describe(new ApiError(r.status, "content")))),
      () => setError("The server could not be reached."),
    );
  }, [url, artifact.media_type]);
  if (error) return <p role="alert">{error}</p>;
  if (artifact.media_type === "image/png")
    return <img className="artifact" src={url} alt={`Artifact ${artifact.artifact_id}`} />;
  return text === null ? <p>Loading…</p> : <pre className="artifact">{text}</pre>;
}

function App() {
  const [state, setState] = useState<"loading" | "signed_out" | "ready" | "error">("loading");
  const [user, setUser] = useState("");
  const [artifacts, setArtifacts] = useState<Artifact[]>([]);
  const [chosen, setChosen] = useState<Artifact | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    get<{ user_id: string; csrf: string }>("api/session").then(
      (s) => {
        setCsrf(s.csrf);
        setUser(s.user_id);
        setState("ready");
        get<{ artifacts: Artifact[] }>("api/artifacts").then(
          (a) => setArtifacts(a.artifacts),
          (e: unknown) => setError(describe(e)),
        );
      },
      (e: unknown) => setState(e instanceof ApiError && e.status === 401 ? "signed_out" : "error"),
    );
  }, []);
  const signOut = () => post("auth/logout", {}).finally(() => { setCsrf(null); setState("signed_out"); });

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
        <button onClick={signOut}>Sign out</button>
      </header>
      {error && <p role="alert">{error}</p>}
      <div className="split">
        <ul className="list">
          {artifacts.length === 0 && <li className="muted">Nothing stored yet.</li>}
          {artifacts.map((a) => (
            <li key={a.artifact_id}>
              <button aria-current={chosen?.artifact_id === a.artifact_id} onClick={() => setChosen(a)}>
                {a.media_type === "image/png" ? "Image" : "Text"} · {Math.ceil(a.size_bytes / 1024)} KB · {a.label}
                <br /><span className="muted mono">{a.artifact_id.slice(0, 16)}…</span>
              </button>
            </li>
          ))}
        </ul>
        <div className="pane">{chosen ? <Content artifact={chosen} /> : <p className="muted">Choose a file.</p>}</div>
      </div>
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<StrictMode><App /></StrictMode>);
