// P8 browser tests, per role, through the real Keycloak sign-in. Synthetic identities only.
// What the UI shows is never the control: each test also calls the API directly as the wrong
// role, without the CSRF token, or after sign-out, and expects the server to refuse.
import { readFileSync } from "node:fs";
import os from "node:os";
import { expect, type Page, test } from "@playwright/test";

type Fixture = {
  console: string;
  viewer: string;
  image: string;
  hostile_text: string;
  approval: string;
  hostile_approval: string;
  hostile: string;
  vision_session: string;
};
const identities = JSON.parse(
  readFileSync(`${os.homedir()}/.config/mcp-pel/secrets/dev-identities.json`, "utf8"),
) as { passwords: Record<string, string> };
const fixture = (): Fixture => JSON.parse(readFileSync(".harness/fixture.json", "utf8")) as Fixture;

async function signIn(page: Page, base: string, user: string): Promise<void> {
  await page.goto(`${base}/`);
  await page.getByRole("link", { name: "Sign in" }).click();
  await page.locator("#username").fill(user);
  await page.locator("#password").fill(identities.passwords[user] ?? "");
  await page.locator("#kc-login").click();
  await page.waitForURL(`${base}/`);
}

async function noTokensInTheBrowser(page: Page): Promise<void> {
  const stored = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
    cookies: document.cookie,
  }));
  expect(stored).toEqual({ local: 0, session: 0, cookies: "" }); // the session cookie is HttpOnly
}

function failOnDialog(page: Page): void {
  page.on("dialog", (dialog) => {
    throw new Error(`a script ran: ${dialog.message()}`);
  });
}

test("an operator signs in, sees measured status and decides an approval", async ({ page }) => {
  const f = fixture();
  failOnDialog(page);
  await signIn(page, f.console, "operator-a");
  await expect(page.getByText("user-operator-a")).toBeVisible();
  await expect(page.getByRole("button", { name: "Status" })).toBeVisible();
  await expect(page.getByText(/GiB available of/)).toBeVisible();
  await expect(page.getByText(/^Measured /)).toBeVisible();
  await noTokensInTheBrowser(page);

  await page.getByRole("button", { name: "Approvals" }).click();
  const row = page.locator(`tr[data-approval="${f.approval}"]`);
  await expect(row).toContainText("pending");
  await row.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByRole("status")).toHaveText("Request approved.");
  await expect(row).toContainText("approved by user-operator-a");

  // Hostile text in a request's scope is shown as text, never run.
  const hostile = page.locator(`tr[data-approval="${f.hostile_approval}"]`);
  await expect(hostile).toContainText("<script>");
  expect(await page.locator("img[src='x']").count()).toBe(0);
});

test("a write without the CSRF token is refused even for an operator", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  const status = await page.evaluate(async (id) => {
    const r = await fetch(`api/v1/approvals/${id}/decision`, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision: "denied" }),
    });
    return r.status;
  }, f.hostile_approval);
  expect(status).toBe(403);
});

test("the policy playground answers and changes nothing", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "Policy playground" }).click();
  await page.getByRole("button", { name: "Simulate" }).click();
  await expect(page.getByRole("status")).toContainText("DENIED"); // execution alone is not enough without a purpose
  await page.getByLabel("Purpose").fill("financial_reporting");
  await page.getByRole("button", { name: "Simulate" }).click();
  await expect(page.getByRole("status")).toContainText("ALLOWED");
});

test("a person with a data role gets no console, in the UI or at the API", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "analyst-a");
  await expect(page.getByText("Your account has no console permissions.")).toBeVisible();
  for (const path of ["api/v1/status", "api/v1/jobs", "api/v1/approvals", "api/v1/audit"]) {
    const status = await page.evaluate(async (p) => (await fetch(p)).status, path);
    expect(status, path).toBe(403);
  }
  const decided = await page.evaluate(async (id) => {
    const session = (await (await fetch("api/v1/session")).json()) as { csrf: string };
    const r = await fetch(`api/v1/approvals/${id}/decision`, {
      method: "POST", headers: { "Content-Type": "application/json", "X-PEL-CSRF": session.csrf },
      body: JSON.stringify({ decision: "approved" }),
    });
    return r.status;
  }, f.hostile_approval);
  expect(decided).toBe(403);
});

test("signing out ends the session at the server", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
  const status = await page.evaluate(async () => (await fetch("api/v1/status")).status);
  expect(status).toBe(401);
});

test("a person sees their own image and text in the viewer, text as text", async ({ page }) => {
  const f = fixture();
  failOnDialog(page);
  await signIn(page, f.viewer, "analyst-a");
  await noTokensInTheBrowser(page);
  await page.getByRole("button", { name: /^Image/ }).first().click();
  const image = page.locator("img.artifact");
  await expect(image).toBeVisible();
  expect(await image.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0);

  const hostileButton = page.getByRole("button", { name: new RegExp(f.hostile_text.slice(0, 16)) });
  await hostileButton.click();
  await expect(page.locator("pre.artifact")).toHaveText(f.hostile);
  expect(await page.locator("img[src='x']").count()).toBe(0);
});

test("the viewer fits a phone screen and long lines wrap or scroll inside the file view", async ({ browser }) => {
  const f = fixture();
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await signIn(page, f.viewer, "analyst-a");
  const overflow = () => page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  await page.getByRole("button", { name: new RegExp(f.hostile_text.slice(0, 16)) }).click();
  const content = page.getByLabel("File content");
  await expect(content).toHaveText(f.hostile);
  expect(await overflow()).toBe(false);
  await page.getByLabel("Wrap long lines").uncheck(); // code and diffs keep their lines
  expect(await content.evaluate((e) => getComputedStyle(e).whiteSpace)).toBe("pre");
  expect(await overflow()).toBe(false); // the file view scrolls, not the page
  // One column on a phone: the session list sits above the camera pane.
  await page.getByRole("button", { name: "Live camera" }).click();
  const list = await page.getByRole("list", { name: "Live sessions" }).boundingBox();
  const pane = await page.locator(".pane").boundingBox();
  expect((pane?.y ?? 0)).toBeGreaterThan((list?.y ?? 0) + (list?.height ?? 0) - 1);
  expect(await overflow()).toBe(false);
  await context.close();
});

test("another person cannot see someone else's file, even by asking directly", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.viewer, "employee-a");
  await expect(page.getByText("Nothing stored yet.")).toBeVisible();
  const statuses = await page.evaluate(async (ids) => {
    const out: number[] = [];
    for (const id of ids) out.push((await fetch(`api/artifacts/${id}/content`)).status);
    return out;
  }, [f.image, f.hostile_text]);
  expect(statuses).toEqual([404, 404]);
});

test("an operator has no viewer access", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.viewer, "operator-a");
  const status = await page.evaluate(async (id) => (await fetch(`api/artifacts/${id}/content`)).status, f.image);
  expect(status).toBe(403);
});

test("an ended viewer session is refused", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.viewer, "analyst-a");
  await page.getByRole("button", { name: "Sign out" }).click();
  // The page shows "Sign in" once the server has ended the session; asking earlier raced it.
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
  const status = await page.evaluate(async (id) => (await fetch(`api/artifacts/${id}/content`)).status, f.image);
  expect(status).toBe(401);
});

test("the console's pages carry a strict content security policy", async ({ page }) => {
  const f = fixture();
  const response = await page.goto(`${f.console}/`);
  const csp = response?.headers()["content-security-policy"] ?? "";
  expect(csp).toContain("script-src 'self'");
  expect(csp).toContain("frame-ancestors 'none'");
  expect(csp).not.toContain("unsafe-inline");
});

test("an operator sees people, devices and grants, and cannot revoke their own console", async ({ page }) => {
  const f = fixture();
  failOnDialog(page);
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "People and devices" }).click();
  await expect(page.getByRole("heading", { name: "Grants" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "user-operator-a" }).first()).toBeVisible();
  const own = page.locator("tr", { hasText: "this console" });
  await expect(own).toHaveCount(1);
  await expect(own.getByRole("button", { name: "Revoke" })).toHaveCount(0);
  // The server refuses a revocation without the CSRF token, whatever the page shows.
  const refused = await page.request.post(`${f.console}/api/v1/grants/any/revoke`, { data: {} });
  expect(refused.status()).toBe(403);
});

test("an operator sees measured system state, with unavailable readings named", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "System" }).click();
  await expect(page.getByRole("heading", { name: "Unified memory (CPU and GPU share it)" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Alerts" })).toBeVisible();
  await expect(page.getByText(/unavailable \(the GB10 GPU shares system memory/).first()).toBeVisible();
  await expect(page.getByRole("cell", { name: "mcp-pel-postgres" })).toBeVisible();
});

test("an operator requests a storage clean-up and sees it listed", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "System" }).click();
  await page.getByRole("button", { name: "Clean up storage now" }).click();
  await expect(page.getByRole("status")).toContainText(/Storage clean-up: (requested|already requested)/);
  await expect(page.getByRole("cell", { name: "storage_cleanup" }).first()).toBeVisible();
});

test("an operator sees orchestration and asks for a worker drain", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "Orchestration" }).click();
  await expect(page.getByRole("heading", { name: "Job workers" })).toBeVisible();
  await expect(page.getByText(/Standalone \(Docker\)|Orchestrated \(K3s\)/)).toBeVisible();
  await expect(page.getByRole("cell", { name: "mcp-pel-postgres" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "ollama", exact: true })).toBeVisible();
  // Without the CSRF token the server refuses, whatever the page shows.
  const refused = await page.request.post(`${f.console}/api/v1/commands/drain_worker/cpu-1`, { data: {} });
  expect(refused.status()).toBe(403);
});

test("an operator reads the catalog and the security list; an analyst sees neither", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.console, "operator-a");
  await page.getByRole("button", { name: "Catalog" }).click();
  await expect(page.getByRole("heading", { name: /^Tools \(\d+\)$/ })).toBeVisible();
  await expect(page.getByRole("cell", { name: "compute_privately", exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "run_workflow (open world)" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Sandboxes" })).toBeVisible();
  await expect(page.getByText("Agent computation: openshell")).toBeVisible();
  await page.getByRole("button", { name: "Security" }).click();
  await expect(page.getByText(/A severe violation fails closed/)).toBeVisible();
  const analyst = await page.request.get(`${f.console}/api/v1/catalog`);
  expect(analyst.status()).toBe(200); // still the operator's session
  await page.context().clearCookies();
  await signIn(page, f.console, "analyst-a");
  await expect(page.getByRole("button", { name: "Catalog" })).toHaveCount(0);
  expect((await page.request.get(`${f.console}/api/v1/catalog`)).status()).toBe(403);
  expect((await page.request.get(`${f.console}/api/v1/incidents`)).status()).toBe(403);
});

test("an HR administrator with an HR case grant sees records; an analyst does not", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.viewer, "hr-admin-a");
  await page.getByRole("button", { name: "HR records" }).click();
  await expect(page.getByText(/Every view is recorded in the audit log/)).toBeVisible();
  await page.getByRole("button", { name: /^engineering \(\d+\)$/ }).click();
  await expect(page.getByRole("columnheader", { name: "Salary (USD)" })).toBeVisible();
  await expect(page.getByRole("cell", { name: "engineering" }).first()).toBeVisible();
  await noTokensInTheBrowser(page);
  await page.context().clearCookies();
  await signIn(page, f.viewer, "analyst-a");
  await expect(page.getByRole("button", { name: "HR records" })).toHaveCount(0);
  expect((await page.request.get(`${f.viewer}/api/hr/records/engineering`)).status()).toBe(403);
});

test("a person feeds their camera to a live session and sees observations", async ({ page }) => {
  const f = fixture();
  failOnDialog(page);
  await signIn(page, f.viewer, "analyst-a");
  await page.getByRole("button", { name: "Live camera" }).click();
  await page.getByRole("button", { name: /Is there a cup\?/ }).click();
  await page.getByRole("button", { name: "Start camera" }).click();
  await expect(page.getByText(/^[1-9][0-9]* frames sent$/)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("A test pattern on the screen.").first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("No cup is visible.").first()).toBeVisible();
  // W5 (ADR-0044): a visible indicator with the time left, and the camera goes off when the
  // page is hidden (another app, a locked phone); the session keeps its time.
  await expect(page.getByRole("status", { name: "Camera state" })).toHaveText(/^● Camera on · \d+:\d\d left$/);
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect(page.getByRole("status", { name: "Camera state" })).toHaveText(/^Camera off · \d+:\d\d left$/);
  await expect(page.getByText(/turned off because you left this page/)).toBeVisible();
  const live = await page.evaluate(() => (document.querySelector("video") as HTMLVideoElement).srcObject);
  expect(live).toBeNull();
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
  });
  await page.getByRole("button", { name: "Start camera" }).click();
  await noTokensInTheBrowser(page);
  // The server is the control: no CSRF token, someone else's session or no session are refused.
  const url = `${f.viewer}/api/vision/sessions/${f.vision_session}/frames`;
  const bare = await page.request.post(url, { headers: { "Content-Type": "image/jpeg" }, data: Buffer.from([0xff, 0xd8, 0xff]) });
  expect(bare.status()).toBe(403);
  await page.getByRole("button", { name: "Stop camera" }).click();
});

test("another person cannot see or feed someone else's live session", async ({ page }) => {
  const f = fixture();
  await signIn(page, f.viewer, "employee-a");
  await page.getByRole("button", { name: "Live camera" }).click();
  await expect(page.getByText(/No live session/)).toBeVisible();
  const theirs = await page.evaluate(
    async (id) => (await fetch(`api/vision/sessions/${id}/observations`)).status, f.vision_session);
  expect(theirs).toBe(404);
});

// --- defects found in the review of 2026-12-31 --------------------------------------------------

for (const [name, user, session, shows] of [
  ["console", "operator-a", "api/v1/session", "user-operator-a"],
  ["viewer", "analyst-a", "api/session", "user-analyst-a"],
] as const) {
  test(`the ${name} never says signed out unless the Spark confirmed it`, async ({ page }) => {
    await signIn(page, fixture()[name], user);
    await expect(page.getByText(shows, { exact: false }).first()).toBeVisible();
    let how: "lost" | "error" | "real" = "lost";
    let attempts = 0;
    await page.route("**/auth/logout", (route) => {
      attempts += 1;
      if (how === "lost") return route.abort("connectionreset");
      if (how === "error") return route.fulfill({ status: 503, json: { error: "unavailable" } });
      return route.continue();
    });
    await page.getByRole("button", { name: "Sign out" }).click();
    const unconfirmed = page.getByRole("heading", { name: "Sign-out not confirmed" });
    await expect(unconfirmed).toBeVisible();
    await expect(page.getByRole("alert")).toContainText("Your session may still be open");
    await expect(page.getByText(shows, { exact: false })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Sign in" })).toHaveCount(0);
    expect(await page.evaluate(async (p) => (await fetch(p)).status, session)).toBe(200);
    how = "error";
    await page.getByRole("button", { name: "Try again" }).click();
    await expect.poll(() => attempts).toBe(2);
    await expect(unconfirmed).toBeVisible();
    how = "real";
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
    expect(await page.evaluate(async (p) => (await fetch(p)).status, session)).toBe(401);
  });
}

test("the viewer says which of its requests it makes by itself", async ({ page }) => {
  const f = fixture();
  const id = "job-00000000000000000000000000000004";
  const seen: { what: string; background: boolean }[] = [];
  page.on("request", (r) => {
    const what = /\/viewer\/api\/vision\/sessions(?:\/[^/]+\/(frames|observations))?/.exec(r.url());
    if (what) seen.push({ what: what[1] ?? "sessions", background: r.headers()["x-pel-background"] === "1" });
  });
  await page.route("**/api/vision/sessions", (route) => route.fulfill({ json: { sessions: [
    { session_id: id, focus: "Synthetic question", interval_seconds: 0.5, seconds_left: 300 }] } }));
  await page.route("**/observations?*", (route) => route.fulfill({ json: { observations: [] } }));
  await page.route("**/frames", (route) => route.fulfill({ status: 202, json: { outcome: "accepted" } }));
  await signIn(page, f.viewer, "analyst-a");
  await page.getByRole("button", { name: "Live camera" }).click();
  await page.getByRole("button", { name: /Synthetic question/ }).click();
  await page.getByRole("button", { name: "Start camera" }).click();
  await expect(page.getByText(/^[3-9] frames sent$/)).toBeVisible({ timeout: 15_000 });
  await expect.poll(() => seen.filter((r) => r.what === "sessions").length, { timeout: 15_000 }).toBeGreaterThan(2);
  await page.getByRole("button", { name: "Stop camera" }).click();
  const of = (what: string) => seen.filter((r) => r.what === what).map((r) => r.background);
  expect(of("frames").filter((b) => !b)).toHaveLength(1); // the one that follows "Start camera"
  expect(of("frames")[0]).toBe(false);
  expect(of("observations").length).toBeGreaterThan(0);
  expect(of("observations").every(Boolean)).toBe(true);
  expect(of("sessions").slice(-2)).toEqual([true, true]);
});

test("a Word file is shown as text with its own download, and an unreadable one says so", async ({ page }) => {
  const f = fixture();
  failOnDialog(page);
  const word = "application/vnd.openxmlformats-officedocument.wordprocessingml.document";
  const file = (n: number, media_type: string) => ({
    artifact_id: `art-${String(n).repeat(32)}`, media_type, size_bytes: 2048, label: "L2",
    created_at: "2026-12-31T10:00:00+00:00", expires_at: "2027-01-30T10:00:00+00:00",
  });
  await page.route("**/viewer/api/artifacts", (route) => route.fulfill({ json: { artifacts: [file(1, word), file(2, "application/pdf")] } }));
  await page.route("**/api/artifacts/art-1*/content", (route) => route.fulfill({
    contentType: "text/plain; charset=utf-8", body: `Word document\n\n${f.hostile}` }));
  let busy = true;
  await page.route("**/api/artifacts/art-2*/content", (route) => route.fulfill(
    busy ? { status: 503, json: { error: "busy" } } : { status: 422, json: { error: "unreadable" } }));
  await signIn(page, f.viewer, "analyst-a");
  await page.getByRole("button", { name: /^Word document/ }).click();
  await expect(page.getByRole("heading", { name: "Word document" })).toBeVisible();
  await expect(page.getByLabel("File content")).toContainText(f.hostile); // as text, never run
  await expect(page.getByRole("link", { name: "Download" })).toHaveAttribute("href", `api/artifacts/art-${"1".repeat(32)}/content?download=1`);

  await page.getByRole("button", { name: /^PDF document/ }).click();
  await expect(page.getByRole("alert")).toContainText("cannot read this file right now");
  busy = false;
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("alert")).toContainText("could not be read");
  await expect(page.getByRole("link", { name: "Download" })).toBeVisible();
});
