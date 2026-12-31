// Talks only to this page's own server. The session lives in an HttpOnly cookie the page cannot
// read; the CSRF token is kept in memory for this page only. Nothing is ever written to
// localStorage, sessionStorage or IndexedDB, and no token ever reaches this code.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
  ) {
    super(`${status} ${code}`);
  }
}

let csrf: string | null = null;

export function setCsrf(token: string | null): void {
  csrf = token;
}

/** ``background``: the page asks by itself (a timer), not because the person did something. Such a
 * request says so, and the Spark does not count it as activity: an unattended page signs out. */
export type Asked = { background?: boolean };
const BACKGROUND = "X-PEL-Background";
const SIGN_OUT_MS = 15_000;

async function call<T>(method: "GET" | "POST", path: string, body?: unknown, asked: Asked = {}, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (asked.background) headers[BACKGROUND] = "1";
  if (method === "POST") {
    headers["Content-Type"] = "application/json";
    if (csrf !== null) headers["X-PEL-CSRF"] = csrf;
  }
  const init: RequestInit = { method, headers, credentials: "same-origin", cache: "no-store" };
  if (body !== undefined) init.body = JSON.stringify(body);
  if (signal) init.signal = signal;
  const response = await fetch(path, init);
  const data: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    const code =
      typeof data === "object" && data !== null && "error" in data
        ? String((data as { error: unknown }).error)
        : "error";
    throw new ApiError(response.status, code);
  }
  return data as T;
}

export const get = <T>(path: string, asked?: Asked): Promise<T> => call<T>("GET", path, undefined, asked);

// One camera frame (E4): the image bytes as the body, with this page's CSRF token. Returns the
// HTTP status; the server answers 202 accepted, 429 too soon, 404 session gone.
export async function postFrame(path: string, frame: Blob, asked: Asked = {}): Promise<number> {
  const headers: Record<string, string> = { "Content-Type": frame.type };
  if (asked.background) headers[BACKGROUND] = "1";
  if (csrf !== null) headers["X-PEL-CSRF"] = csrf;
  const response = await fetch(path, {
    method: "POST", headers, body: frame, credentials: "same-origin", cache: "no-store",
  });
  return response.status;
}
export const post = <T>(path: string, body: unknown): Promise<T> => call<T>("POST", path, body);

/** True only when the Spark confirmed it, or had already ended the session (401). The CSRF token is
 * kept until then, because trying again needs it. */
export async function signOut(): Promise<boolean> {
  const done = await call<{ signed_out?: unknown }>("POST", "auth/logout", {}, {}, AbortSignal.timeout(SIGN_OUT_MS)).then(
    (answer) => answer.signed_out === true,
    (e: unknown) => e instanceof ApiError && e.status === 401,
  );
  if (done) csrf = null;
  return done;
}

export function describe(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 401) return "Your session has ended. Sign in again.";
    if (error.status === 403) return "You are not allowed to do that.";
    if (error.status === 404) return "Not found.";
    if (error.status === 409) return "That request is no longer pending.";
    return `The server refused the request (${error.code}).`;
  }
  return "The server could not be reached.";
}
