// The workspace's client for its own API (W1, ADR-0035). Same rules as the console and viewer:
// the session is an HttpOnly cookie this code cannot read; the CSRF token lives in memory only;
// nothing is written to localStorage, sessionStorage or IndexedDB; no token reaches this code.
// Paths are relative to /workspace/.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly reviewId: string | null = null,
  ) {
    super(`${status} ${code}`);
  }
}

/** The page lost sight of a job it started: the job itself may still be running on the Spark. */
export class JobUnknown extends ApiError {
  constructor(status: number, code: string, readonly finished = false) {
    super(status, code);
  }
}

let csrf: string | null = null;
/** Set once the person signs out: nothing more is asked in their name, by any loop left running. */
let leaving = false;

/** Raised on the window when the server says the session has ended (401) on any request, so the
 * page closes at once instead of at its next status check (W6). */
export const SIGNED_OUT = "pel:signed-out";

export function setCsrf(token: string | null): void {
  csrf = token;
}

type Method = "GET" | "PUT" | "POST" | "PATCH" | "DELETE";

/** ``background``: the page asks by itself (a timer), not because the person did something. Such a
 * request says so, and the Spark does not count it as activity: an unattended page signs out. */
export type Asked = { background?: boolean };
const ASKED: Asked = {};
/** What only the page itself ever asks for, whichever screen does it. */
const ONLY_POLLED = new Set(["voice", "tools/get_vision_observations"]);
const SIGN_OUT_MS = 15_000;

/** ``signal`` belongs to signing out, the one request still sent once the person is leaving. */
async function send(method: Method, path: string, body?: unknown, { background }: Asked = ASKED, signal?: AbortSignal): Promise<Response> {
  if (leaving && signal === undefined) throw new ApiError(401, "signed_out");
  const headers: Record<string, string> = { Accept: "application/json" };
  if (background) headers["X-PEL-Background"] = "1";
  if (method !== "GET") {
    headers["Content-Type"] = body instanceof Blob ? body.type : "application/json";
    if (csrf !== null) headers["X-PEL-CSRF"] = csrf;
  }
  const init: RequestInit = { method, headers, credentials: "same-origin", cache: "no-store" };
  if (body !== undefined) init.body = body instanceof Blob ? body : JSON.stringify(body);
  if (signal) init.signal = signal;
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "unreachable");
  }
  if (response.status === 401) {
    csrf = null;
    window.dispatchEvent(new Event(SIGNED_OUT));
  }
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => ({}));
    const code =
      typeof data === "object" && data !== null && "error" in data
        ? String((data as { error: unknown }).error)
        : "error";
    const review =
      typeof data === "object" && data !== null && "review_id" in data ? String((data as { review_id: unknown }).review_id) : null;
    throw new ApiError(response.status, code, review);
  }
  return response;
}

async function call<T>(method: Method, path: string, body?: unknown, asked: Asked = ASKED): Promise<T> {
  const background = asked.background ?? ONLY_POLLED.has(path);
  return (await (await send(method, `api/v1/${path}`, body, { background })).json().catch(() => ({}))) as T;
}

/** True only when the Spark confirmed it, or had already ended the session (401). The CSRF token is
 * kept until then, because trying again needs it. */
async function signOut(): Promise<boolean> {
  leaving = true;
  try {
    const answer: unknown = await (await send("POST", "auth/logout", {}, ASKED, AbortSignal.timeout(SIGN_OUT_MS))).json().catch(() => null);
    if (typeof answer !== "object" || answer === null || (answer as { signed_out?: unknown }).signed_out !== true) return false;
    csrf = null;
    return true;
  } catch (e) {
    return e instanceof ApiError && e.status === 401;
  }
}

export const api = {
  get: <T>(path: string, asked?: Asked) => call<T>("GET", path, undefined, asked),
  put: <T>(path: string, body: unknown) => call<T>("PUT", path, body),
  post: <T>(path: string, body: unknown, asked?: Asked) => call<T>("POST", path, body, asked),
  patch: <T>(path: string, body: unknown) => call<T>("PATCH", path, body),
  remove: <T>(path: string) => call<T>("DELETE", path),
  /** One recording of a voice session (A1): the WAV itself as the body. */
  sound: <T>(path: string, wav: Blob) => call<T>("POST", path, wav),
  /** One spoken answer (A1): text in, WAV out, kept only in this page's memory. The page reads
   * answers aloud by itself. */
  speech: async (path: string, body: unknown): Promise<ArrayBuffer> => (await send("POST", `api/v1/${path}`, body, { background: true })).arrayBuffer(),
  signOut,
};

export function describe(error: unknown): string {
  if (error instanceof JobUnknown) {
    const silent = error.status === 0 || error.status === 408 || error.status === 429 || error.status >= 500;
    const why = silent ? "The Spark did not answer." : describe(new ApiError(error.status, error.code));
    if (error.finished) return `${why} The job itself has finished: it is listed under Job history on the Automation screen.`;
    return `${why} The job may still be running: look for it under Job history on the Automation screen.`;
  }
  if (error instanceof ApiError) {
    if (error.status === 0) return "The Spark cannot be reached. Check your connection.";
    if (error.status === 401) return "Your session has ended. Sign in again.";
    if (error.code === "approval_required") return `This needs the owner's approval first (request ${error.reviewId ?? "pending"}).`;
    if (error.status === 403) return "You are not allowed to do that.";
    if (error.status === 404) return "Not found.";
    if (error.status === 429) return "Too many requests. Wait a moment and try again.";
    return `The server refused the request (${error.code}).`;
  }
  return "Something went wrong.";
}

export type Session = {
  user_id: string;
  roles: string[];
  device_id: string;
  device_enrolled: boolean;
  purpose: string | null;
  csrf: string;
  sections: string[];
  api_version: string;
  modes: Mode[];
  memory_allowed: boolean;
  voice: boolean;
};

export type Status = {
  gateway: string;
  state: string;
  emergency_stop: boolean;
  tools: { tool: string; application: string; pool_load: string | null }[];
};

export type Tool = {
  name: string;
  description: string;
  group: string;
  kind: "read" | "write";
  destructive: boolean;
  input_schema: InputSchema;
  /** Runs from a message without a further click: it only reads, or makes a private result. */
  runs_directly: boolean;
  /** False for the three that have their own button: attaching a file and the microphone. */
  from_chat: boolean;
};

/** The part of a tool's JSON Schema a form needs. */
export type InputSchema = {
  type?: string; properties?: Record<string, InputSchema>; required?: string[]; enum?: (string | number)[];
  items?: InputSchema; pattern?: string; minimum?: number; maximum?: number; maxLength?: number;
};

/** What the local model suggested for a message (ADR-0060); ``talk`` is an ordinary answer. */
export type Proposal = { tool: string; arguments: Record<string, unknown>; missing: string[]; runs_directly: boolean };

export type Model = {
  id: string;
  application: string;
  kind: string;
  licence: string;
  support: string;
  tools: string[];
};

export type Backend = {
  id: string;
  engine: string;
  model: string;
  precision: string;
  role: string;
  support: string;
  state: "ready" | "cold" | "unavailable";
  reason: string;
  structured_output: boolean;
  used_by: string[];
};

export type Preferences = {
  theme: "system" | "light" | "dark";
  text_preference: "quality" | "speed";
  reduce_motion: boolean;
  memory_enabled: boolean;
  notify_finished: boolean;
};

export type BrowserSession = {
  handle: string;
  label: string;
  address: "loopback" | "tailnet";
  current: boolean;
  started_seconds_ago: number;
  seen_seconds_ago: number;
};

export type Mode = "assistant" | "auto" | "text";

export type ConversationSummary = { id: string; title: string; project_id: string | null; updated_at: string };

export type Project = { id: string; name: string };

export type ChatMessage = {
  id: string;
  conversation_id: string;
  seq: number;
  role: "user" | "assistant";
  mode: Mode;
  created_at: string;
  body?: string | null;
  tool?: string;
  reply_to?: string;
  state?: string;
  attempts?: number;
  waiting_for?: string;
  result?: unknown;
  /** A written answer as far as it is written (ADR-0063); only while it is running. */
  partial?: string;
  error_code?: string;
  /** ``assistant`` mode: the step that suggests a tool, or a tool run with its inputs. */
  step?: "choice" | "run";
  arguments?: Record<string, unknown>;
  proposal?: Proposal;
  superseded?: boolean;
};

export type MemoryItem = { id: string; body: string; created_at: string };

/** One gateway call through the workspace's allowlisted relay (W3): the gateway decides it. */
export function tool<T>(name: string, args: Record<string, unknown> = {}, asked?: Asked): Promise<T> {
  return api.post<T>(`tools/${name}`, args, asked);
}

/** A person's own job, as `list_my_jobs` reports it (W4): never a request or a result. */
export type MyJob = { job_id: string; tool: string; state: string; created_at: string; updated_at: string; attempts: number; error_code: string | null };
export const FINISHED = new Set(["succeeded", "failed", "canceled", "timed_out"]);
