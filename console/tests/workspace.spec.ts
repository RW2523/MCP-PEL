// W1 workspace browser tests (ADR-0035), through the real Keycloak sign-in. Synthetic identities
// only. As for the console and viewer, what the page shows is never the control: each test also
// calls the API directly in the wrong way and expects the server to refuse.
import { readFileSync } from "node:fs";
import os from "node:os";
import { type Browser, expect, type Page, test } from "@playwright/test";
import { making, MOST, parts, playing, spoken } from "../src/workspace/say";

const identities = JSON.parse(
  readFileSync(`${os.homedir()}/.config/mcp-pel/secrets/dev-identities.json`, "utf8"),
) as { passwords: Record<string, string> };
const base = (): string =>
  (JSON.parse(readFileSync(".harness/fixture.json", "utf8")) as { workspace: string }).workspace;

async function signIn(page: Page, user: string): Promise<void> {
  await page.goto(`${base()}/`);
  await page.getByRole("link", { name: "Sign in" }).click();
  await page.locator("#username").fill(user);
  await page.locator("#password").fill(identities.passwords[user] ?? "");
  await page.locator("#kc-login").click();
  await page.waitForURL(`${base()}/`);
}

async function newPerson(browser: Browser, user: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await signIn(page, user);
  return page;
}

test("a person signs in, finds their tools and keeps nothing in the browser", async ({ page }) => {
  page.on("dialog", (d) => {
    throw new Error(`a script ran: ${d.message()}`);
  });
  await signIn(page, "employee-a");
  await expect(page.getByText("user-employee-a")).toBeVisible();
  await expect(page.getByText("Connected", { exact: false }).first()).toBeVisible();
  await page.getByRole("link", { name: "Tools" }).click();
  await expect(page.getByRole("heading", { name: "Tools", level: 1 })).toBeVisible();
  await page.getByPlaceholder("Search tools").fill("generate_text");
  await expect(page.locator("code", { hasText: "generate_text" })).toBeVisible();
  await expect(page.locator("code", { hasText: "compute_privately" })).toHaveCount(0);
  await page.getByRole("link", { name: "Models" }).click();
  await expect(page.getByRole("heading", { name: "Inference backends" })).toBeVisible();
  const stored = await page.evaluate(() => ({
    local: window.localStorage.length,
    session: window.sessionStorage.length,
    cookies: document.cookie,
  }));
  expect(stored).toEqual({ local: 0, session: 0, cookies: "" }); // the session cookie is HttpOnly
});

test("preferences are saved on the Spark and a write without CSRF is refused", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByText("Dark", { exact: true }).click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status")).toHaveText("Saved.");
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.reload();
  await expect(page.locator("html")).toHaveClass(/dark/);
  const refused = await page.evaluate(async () => {
    const r = await fetch("api/v1/preferences", {
      method: "PUT", credentials: "same-origin", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ theme: "light", text_preference: "quality", reduce_motion: false }),
    });
    return r.status;
  });
  expect(refused).toBe(403);
  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByText("Same as this device").click();
  await page.getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("status")).toHaveText("Saved.");
});

test("a person signs another browser out", async ({ page, browser }) => {
  await signIn(page, "analyst-a");
  const other = await newPerson(browser, "analyst-a");
  await page.getByRole("link", { name: "Sessions" }).click();
  await expect(page.getByText("this browser")).toBeVisible();
  await page.getByRole("button", { name: "Sign out all other sessions" }).click();
  await expect(page.getByRole("status")).toContainText("Ended");
  const status = await other.evaluate(async () => (await fetch("api/v1/session")).status);
  expect(status).toBe(401);
  await other.context().close();
});

test("the operator role and a signed-out browser get nothing", async ({ page }) => {
  await signIn(page, "operator-a");
  await expect(page.getByText("not available for your account")).toBeVisible();
  const api = await page.evaluate(async () => (await fetch("api/v1/capabilities")).status);
  expect(api).toBe(403);
  await page.context().clearCookies();
  expect(await page.evaluate(async () => (await fetch("api/v1/capabilities")).status)).toBe(401);
});

test("it installs as an app, starts offline and never caches an API answer", async ({ page }) => {
  await signIn(page, "employee-a");
  const scope = await page.evaluate(async () => (await navigator.serviceWorker.ready).scope);
  expect(scope).toBe(`${base()}/`);
  await page.reload(); // now controlled by the worker
  await expect(page.getByText("user-employee-a")).toBeVisible();
  const cached = await page.evaluate(async () => {
    const urls: string[] = [];
    for (const name of await caches.keys()) {
      for (const request of await (await caches.open(name)).keys()) urls.push(request.url);
    }
    return urls;
  });
  expect(cached.length).toBeGreaterThan(0);
  expect(cached.filter((u) => u.includes("/api/") || u.includes("/auth/"))).toEqual([]);
  await page.context().setOffline(true);
  await page.reload();
  await expect(page.getByText("The Spark cannot be reached")).toBeVisible();
  await page.context().setOffline(false);
});

test("on a phone-sized screen the navigation sits at the bottom, four sections and More", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await signIn(page, "employee-a");
  await expect(page.getByRole("navigation", { name: "Workspace", exact: true })).toBeHidden();
  const nav = page.getByRole("navigation", { name: "Workspace on a phone" });
  const box = await nav.boundingBox();
  expect(box).not.toBeNull();
  expect((box?.y ?? 0) + (box?.height ?? 0)).toBeGreaterThan(800);
  // W5 (ADR-0044): at most four sections at the bottom, Home first; the rest behind More.
  const shown = await nav.getByRole("link").allTextContents();
  expect(shown.length).toBeLessThanOrEqual(4);
  expect(shown[0]).toBe("Home");
  expect(shown).toContain("Live");
  await nav.getByRole("button", { name: "More" }).click();
  await nav.getByRole("list", { name: "More sections" }).getByRole("link", { name: "Sessions" }).click();
  await expect(page.getByText("this browser")).toBeVisible();
  await expect(nav.getByRole("list", { name: "More sections" })).toHaveCount(0); // closed again
  const wide = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
  expect(wide).toBe(false); // nothing widens the page past the phone's screen
  await context.close();
});

// --- W5 mobile and live interaction (ADR-0044) ----------------------------------------------

test("a person starts a live session on a phone, sees it on every screen and stops it", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await page.addInitScript(() => {
    // Count permission prompts and record what a notification would say, without showing one.
    const w = window as unknown as { asked: number; shown: string[] };
    w.asked = 0;
    w.shown = [];
    let permission: NotificationPermission = "default";
    Object.defineProperty(window.Notification, "permission", { get: () => permission });
    window.Notification.requestPermission = async () => { w.asked += 1; permission = "granted"; return permission; };
    ServiceWorkerRegistration.prototype.showNotification = async function (title: string, options?: NotificationOptions) {
      w.shown.push(JSON.stringify({ title, body: options?.body }));
    };
  });
  await signIn(page, "employee-a");
  const asked = () => page.evaluate(() => (window as unknown as { asked: number }).asked);
  // Notifications: off by default, asked for only from the person's click, content-free.
  await page.goto(`${base()}/#/settings`);
  const notify = page.getByLabel("Tell me on this device when a job finishes");
  await expect(notify).not.toBeChecked();
  expect(await asked()).toBe(0);
  await notify.check();
  expect(await asked()).toBe(1);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Install as an app" })).toBeVisible();

  await page.goto(`${base()}/#/live`);
  await page.getByLabel("Question", { exact: true }).fill("Is the window open?");
  await page.getByLabel("Lifetime").selectOption("1");
  await page.getByRole("button", { name: "Start session" }).click();
  // The harness's own session holds the vision slot, so this one waits; either way it shows.
  await expect(page.getByRole("heading", { name: "Live session" })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("link", { name: "Open camera" })).toHaveAttribute("href", "/viewer/#vision");
  const indicator = page.getByRole("group", { name: "Live camera session" });
  await expect(indicator).toBeVisible();
  await page.goto(`${base()}/#/home`);
  await expect(indicator).toBeVisible(); // on every screen while it runs
  await indicator.getByRole("button", { name: "Stop" }).click();
  await expect(indicator).toHaveCount(0, { timeout: 15_000 });
  await page.goto(`${base()}/#/live`);
  await expect(page.getByRole("button", { name: "Start session" })).toBeVisible();
  // The finished job raised one notice, with the fixed text only.
  await expect.poll(() => page.evaluate(() => (window as unknown as { shown: string[] }).shown), { timeout: 20_000 })
    .toEqual([JSON.stringify({ title: "MCP-PEL", body: "A job finished. Open the workspace to see it." })]);
  // The server is the control: someone else cannot read or stop the harness's session.
  const theirs = await page.evaluate(async () => {
    const s = await (await fetch("api/v1/session")).json() as { csrf: string };
    const jobs = await (await fetch("api/v1/tools/list_my_jobs", { method: "POST", headers: { "Content-Type": "application/json", "X-PEL-CSRF": s.csrf }, body: "{}" })).json() as { jobs: { tool: string; state: string }[] };
    return jobs.jobs.filter((j) => j.tool === "start_vision_session" && !["succeeded", "failed", "canceled", "timed_out"].includes(j.state)).length;
  });
  expect(theirs).toBe(0);
  await page.goto(`${base()}/#/settings`);
  await page.getByLabel("Tell me on this device when a job finishes").uncheck();
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("status").filter({ hasText: "Saved." })).toBeVisible();
  await context.close();
});

// --- W2 conversations (ADR-0036) ------------------------------------------------------------

test("a person chats with the local model and the answer renders as text, never as markup", async ({ page, browser }) => {
  const outside: string[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(base().replace(/\/workspace$/, "")) && !r.url().includes(":8443/") && !r.url().includes(":18080/")) outside.push(r.url());
  });
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Message").fill("Synthetic: summarise my fruit");
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Nothing has run" })).toBeVisible();
  await page.getByRole("button", { name: "Send" }).click();
  const answer = page.getByRole("article", { name: "Answer" }).last();
  await expect(answer.getByRole("heading", { name: "Synthetic summary" })).toBeVisible({ timeout: 30_000 });
  await expect(answer.getByRole("cell", { name: "apples" })).toBeVisible();
  await expect(answer.locator("pre code")).toHaveText("print(42)");
  await expect(answer.getByText("(https://example.invalid/x)")).toBeVisible();
  await expect(answer.getByText("<img src=x", { exact: false })).toBeVisible(); // shown as text
  expect(await answer.locator("img, a[href*='example.invalid'], script").count()).toBe(0);
  expect(await page.title()).not.toBe("pwned");
  expect(outside).toEqual([]);

  // rename, then find it from another browser of the same person (cross-device)
  await page.getByRole("button", { name: "Rename" }).click();
  await page.getByLabel("Conversation title").fill("Synthetic fruit talk");
  await page.getByRole("button", { name: "Save title" }).click();
  await expect(page.getByRole("heading", { name: "Synthetic fruit talk" })).toBeVisible();
  const other = await newPerson(browser, "employee-a");
  await other.getByRole("link", { name: "Chat" }).click();
  await other.getByPlaceholder("Search conversations").fill("summarise my fruit");
  await other.getByRole("link", { name: "Synthetic fruit talk" }).click();
  await expect(other.getByRole("heading", { name: "Synthetic summary" })).toBeVisible();
  const conversation = /#\/chat\/([0-9a-f-]{36})$/.exec(other.url())?.[1] ?? "";
  await other.context().close();

  // someone else gets nothing, even by asking the API directly
  const stranger = await newPerson(browser, "analyst-a");
  const seen = await stranger.evaluate(async (id) => (await fetch(`api/v1/conversations/${id}`)).status, conversation);
  expect(seen).toBe(404);
  await stranger.context().close();

  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByText("Choose a conversation or start a new one.")).toBeVisible();
  const gone = await page.evaluate(async (id) => (await fetch(`api/v1/conversations/${id}`)).status, conversation);
  expect(gone).toBe(404);
});

test("saved notes are the person's own and memory is off until they turn it on", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Saved notes" })).toBeVisible();
  const mine = page.getByRole("listitem").filter({ hasText: "Synthetic note: I like short answers" });
  await expect(page.getByRole("button", { name: "Add note" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  while ((await mine.count()) > 0) { // notes left by an earlier run
    const left = await mine.count();
    await mine.first().getByRole("button", { name: "Delete" }).click();
    await expect(mine).toHaveCount(left - 1);
  }
  await page.getByLabel("New note").fill("Synthetic note: I like short answers");
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByText("Synthetic note: I like short answers").first()).toBeVisible();
  await expect(page.getByLabel("Use my saved notes as context for text messages")).not.toBeChecked();
  const forged = await page.evaluate(async () => (await fetch("api/v1/memory", {
    method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body: "forged" }) })).status);
  expect(forged).toBe(403); // no CSRF token
  await expect(mine).toHaveCount(1);
  await mine.first().getByRole("button", { name: "Delete" }).click();
  await expect(mine).toHaveCount(0);
});

// --- W3 knowledge and the knowledge graph (ADR-0037) -----------------------------------------

const shortId = (id: string) => `${id.slice(0, 8)}…${id.slice(-4)}`;

test("a person uploads a file, builds its knowledge graph, explores it and gets a cited answer", async ({ page }) => {
  await signIn(page, "analyst-a");
  await page.getByRole("link", { name: "Knowledge" }).click();
  await expect(page.getByRole("heading", { name: "Your files" })).toBeVisible();

  const stored = page.waitForResponse((r) => r.url().endsWith("/api/v1/tools/store_artifact"));
  await page.locator("input[type=file]").setInputFiles({
    name: "synthetic-report.txt", mimeType: "text/plain",
    buffer: Buffer.from("Synthetic project report.\n\nMaria Lopez works for Acme Corp. Acme Corp is located in Lisbon."),
  });
  const artifact = ((await (await stored).json()) as { artifact_id: string }).artifact_id;
  await expect(page.getByRole("status").filter({ hasText: "Stored synthetic-report.txt" })).toBeVisible();

  const file = page.getByRole("listitem").filter({ hasText: shortId(artifact) });
  const indexed = page.waitForResponse(async (r) => r.url().endsWith("/tools/get_job_result") && (await r.text()).includes('"document_id"'));
  await file.getByRole("button", { name: "Make searchable" }).click();
  const document = ((await (await indexed).json()) as { result: { document_id: string } }).result.document_id;
  await expect(page.getByRole("status").filter({ hasText: "Searchable now" })).toBeVisible({ timeout: 30_000 });

  const row = page.getByRole("listitem").filter({ hasText: shortId(document) });
  await row.getByRole("button", { name: "Build graph" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Graph built: 3 entities, 2 relations" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("2 proposed without a sentence that states them")).toBeVisible();
  await expect(row.getByText("graph: 3 entities, 2 relations")).toBeVisible();

  await page.getByLabel("Entity").fill("Acme Corp");
  await page.getByRole("button", { name: "Look up" }).click();
  const drawing = page.getByRole("img", { name: "Knowledge graph" });
  await expect(drawing.getByText("Lisbon", { exact: true })).toBeVisible();
  await expect(page.getByRole("cell", { name: "works for" }).first()).toBeVisible();
  expect(await page.getByText("Atlantis").count()).toBe(0); // invented by the model, dropped
  await expect(page.getByRole("cell", { name: "“Acme Corp is located in Lisbon.”" }).first()).toBeVisible();

  // ADR-0046: a second document denies the first; the graph and the answer both say so.
  const second = await page.evaluate(async () => {
    const { csrf } = (await (await fetch("api/v1/session")).json()) as { csrf: string };
    const call = async (name: string, body: unknown): Promise<Record<string, unknown>> => {
      const r = await fetch(`api/v1/tools/${name}`, { method: "POST", body: JSON.stringify(body),
        headers: { "Content-Type": "application/json", "X-PEL-CSRF": csrf } });
      return (await r.json()) as Record<string, unknown>;
    };
    const finish = async (job: Record<string, unknown>): Promise<Record<string, unknown>> => {
      for (let i = 0; i < 60; i += 1) {
        const now = await call("get_job_status", { job_id: job.job_id });
        if (now.state === "succeeded") return (await call("get_job_result", { job_id: job.job_id })).result as Record<string, unknown>;
        await new Promise((r) => setTimeout(r, 300));
      }
      throw new Error("the job did not finish");
    };
    const file = await call("store_artifact", { media_type: "text/plain", content_base64: btoa("Maria Lopez no longer works for Acme Corp.") });
    const made = await finish(await call("index_document", { artifact_id: file.artifact_id, wait_seconds: 0 }));
    const built = await finish(await call("build_knowledge_graph", { document_id: made.document_id, wait_seconds: 0 }));
    return { file: file.artifact_id as string, document: made.document_id as string, denied: built.denied as number };
  });
  expect(second.denied).toBe(1);
  await page.getByLabel("Entity").fill("Maria Lopez");
  await page.getByRole("button", { name: "Look up" }).click();
  const conflicts = page.getByRole("group", { name: "Possible contradictions" });
  await expect(conflicts.first().getByText("“Maria Lopez no longer works for Acme Corp.”").first()).toBeVisible();

  await page.getByLabel("Question").fill("Who does Maria Lopez work for?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const cited = page.getByLabel("Cited answer");
  await expect(cited.getByText("Maria Lopez works for Acme Corp [1].")).toBeVisible({ timeout: 30_000 });
  await expect(cited.getByText("Every citation and number traced")).toBeVisible();
  await expect(cited.getByText("Disputed: your documents also say something that contradicts this answer.")).toBeVisible();

  const exported = page.waitForResponse((r) => r.url().endsWith("/tools/export_knowledge_graph"));
  await row.getByRole("button", { name: "Save graph as file" }).click();
  const saved = ((await (await exported).json()) as { artifact_id: string }).artifact_id;
  await expect(page.getByRole("status").filter({ hasText: "Graph saved with 2 relations" })).toBeVisible();
  await expect(page.getByRole("listitem").filter({ hasText: shortId(saved) })).toBeVisible();
  await page.evaluate(async ({ files, document }) => {
    const { csrf } = (await (await fetch("api/v1/session")).json()) as { csrf: string };
    const headers = { "Content-Type": "application/json", "X-PEL-CSRF": csrf };
    for (const artifact_id of files) await fetch("api/v1/tools/delete_artifact", { method: "POST", headers, body: JSON.stringify({ artifact_id }) });
    await fetch("api/v1/tools/delete_document", { method: "POST", headers, body: JSON.stringify({ document_id: document }) });
  }, { files: [saved, second.file], document: second.document });

  const unlisted = await page.evaluate(async () => (await fetch("api/v1/tools/compute_privately", { method: "POST" })).status);
  expect(unlisted).toBe(403); // no CSRF token: refused before the allowlist is even consulted

  page.once("dialog", (d) => void d.accept());
  await row.getByRole("button", { name: "Remove" }).click();
  // (the answer above still lists its facts; the document's own row is gone)
  await expect(row.filter({ has: page.getByRole("button", { name: "Rebuild graph" }) })).toHaveCount(0);
  await expect(page.getByLabel("Entity")).toBeVisible();
  page.once("dialog", (d) => void d.accept());
  await file.getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: shortId(artifact) })).toHaveCount(0);
});

test("a photo of a page is uploaded, read, and marked as read by a model", async ({ page }) => {
  await signIn(page, "analyst-a");
  await page.getByRole("link", { name: "Knowledge" }).click();
  const stored = page.waitForResponse((r) => r.url().endsWith("/api/v1/tools/store_artifact"));
  await page.locator("input[type=file]").setInputFiles({
    name: "receipt.JPG", mimeType: "image/jpeg", buffer: readFileSync("tests/page.jpg"),
  });
  const artifact = ((await (await stored).json()) as { artifact_id: string }).artifact_id;
  const file = page.getByRole("listitem").filter({ hasText: shortId(artifact) });
  await expect(file.getByRole("button", { name: "Make searchable" })).toHaveCount(0);
  await expect(file.getByRole("button", { name: "Analyze" })).toHaveCount(0); // describing takes a PNG
  await file.getByRole("button", { name: "Read text" }).click();
  await expect(page.getByText("INVOICE 42")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("A local model read this from a picture.")).toBeVisible();
  page.once("dialog", (d) => void d.accept());
  await file.getByRole("button", { name: "Delete" }).click();
  await expect(file).toHaveCount(0);
});

// --- W4 automation (ADR-0039) -------------------------------------------------------------------

test("a person previews a reviewed workflow, sees it wait for approval, and follows it", async ({ page }) => {
  await signIn(page, "analyst-a");
  await page.getByRole("link", { name: "Automation" }).click();
  await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();
  await page.getByLabel("Workflow").selectOption("department_brief_reviewed_v1");
  await page.getByLabel("department").fill("sales");
  await page.getByLabel("topic").fill("Synthetic W4 browser topic");
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(page.getByRole("status").filter({ hasText: "Nothing has run" })).toBeVisible();
  const asked = page.waitForResponse((r) => r.url().endsWith("/tools/run_workflow"));
  await page.getByRole("button", { name: "Run workflow" }).click();
  const answer = (await (await asked).json()) as { error: string; review_id: string };
  expect(answer.error).toBe("approval_required");
  await expect(page.getByRole("status").filter({ hasText: "This needs the owner's approval first" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Approvals and access" })).toBeVisible();
  // the screen refreshes the approval list at once; this run's request is pending
  const request = page.getByRole("listitem").filter({ hasText: "workflow: department brief reviewed v1" }).filter({ hasText: "pending" });
  await expect(request.first()).toBeVisible({ timeout: 5_000 });
  await expect(page.getByRole("heading", { name: "Job history" })).toBeVisible();
  const refused = await page.evaluate(async () => (await fetch("api/v1/tools/list_my_jobs", { method: "POST" })).status);
  expect(refused).toBe(403); // the relay needs the CSRF token, even for a listing
});

test("a browser task waits for the owner twice, never decides here, and can be stopped", async ({ page, browser }) => {
  test.setTimeout(90_000);
  const consoleUrl = (JSON.parse(readFileSync(".harness/fixture.json", "utf8")) as { console: string }).console;
  const owner = await (await browser.newContext()).newPage();
  await owner.goto(`${consoleUrl}/`);
  await owner.getByRole("link", { name: "Sign in" }).click();
  await owner.locator("#username").fill("operator-a");
  await owner.locator("#password").fill(identities.passwords["operator-a"] ?? "");
  await owner.locator("#kc-login").click();
  await owner.waitForURL(`${consoleUrl}/`);
  const approve = async (id: string, shows: string): Promise<void> => {
    await owner.reload();
    await owner.getByRole("button", { name: "Approvals" }).click();
    const row = owner.locator(`tr[data-approval="${id}"]`);
    await expect(row).toContainText(shows); // the owner reads exactly what will happen
    await row.getByRole("button", { name: "Approve" }).click();
    await expect(owner.getByRole("status")).toHaveText("Request approved.");
  };

  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Automation" }).click();
  const card = page.locator("section", { has: page.getByRole("heading", { name: "Browser tasks" }) });
  await expect(card.getByText("No real computer or browser is controlled", { exact: false })).toBeVisible();
  const run = Math.random().toString(36).replace(/[^a-z]/g, "");
  const begin = async (task: string): Promise<void> => {
    await card.getByLabel("Browser task").fill(task);
    const asked = page.waitForResponse((r) => r.url().endsWith("/tools/execute_browser_task"));
    await card.getByRole("button", { name: "Start browser task" }).click();
    const { error, review_id: id } = (await (await asked).json()) as { error: string; review_id: string };
    expect(error).toBe("approval_required");
    await approve(id, task);
    await card.getByRole("button", { name: "Start browser task" }).click();
  };

  await begin(`File a claim for 35 (${run})`);
  const session = card.getByLabel("Browser session");
  const held = session.getByRole("status").filter({ hasText: "waiting for the owner" });
  await expect(held).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("button", { name: /approve/i })).toHaveCount(0); // shown, never decided here
  const id = /apr-[0-9a-f]{32}/.exec((await held.textContent()) ?? "")?.[0] ?? "";
  await expect(page.getByRole("listitem").filter({ hasText: "browser action: submit" }).filter({ hasText: "pending" }).first()).toBeVisible();
  await approve(id, "Team lunch");
  await expect(session.getByText("Claim 1 received for 35.")).toBeVisible({ timeout: 15_000 });
  await expect(session.getByText("simulated", { exact: true })).toBeVisible();
  await expect(session.getByRole("link", { name: "open in the managed viewer" })).toBeVisible();
  await expect(card.locator("img")).toHaveCount(0);

  await begin(`File a claim for 8 (${run})`);
  await expect(held).toBeVisible({ timeout: 15_000 });
  await page.reload(); // the running session is picked up again
  await page.getByRole("link", { name: "Automation" }).click();
  await expect(held).toBeVisible({ timeout: 15_000 });
  await card.getByRole("button", { name: "Stop session" }).click();
  await expect(session.getByText("canceled", { exact: true })).toBeVisible({ timeout: 15_000 });
});

// --- W6 workspace validation ----------------------------------------------------------------

const SCREENS = [
  { name: "desktop", width: 1440, height: 900 },
  { name: "tablet landscape", width: 1024, height: 768 },
  { name: "tablet portrait", width: 768, height: 1024 },
  { name: "small phone", width: 360, height: 640 },
];

test("every section fits desktop, tablet and small phone screens", async ({ browser }) => {
  test.setTimeout(240_000);
  for (const screen of SCREENS) {
    const context = await browser.newContext({ viewport: { width: screen.width, height: screen.height } });
    const page = await context.newPage();
    await signIn(page, "employee-a");
    const sections = await page.evaluate(async () => ((await (await fetch("api/v1/session")).json()) as { sections: string[] }).sections);
    expect(sections.length).toBeGreaterThan(4);
    const desktop = screen.width >= 768; // Tailwind's md breakpoint
    for (const section of sections) {
      await page.evaluate((s) => { window.location.hash = `#/${s}`; }, section);
      await expect(page.locator("#main")).toBeVisible();
      const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
      expect(wide, `${screen.name} ${section}`).toBeLessThanOrEqual(0);
      const nav = page.getByRole("navigation", { name: desktop ? "Workspace" : "Workspace on a phone", exact: true });
      await expect(nav, `${screen.name} ${section}`).toBeVisible();
    }
    await context.close();
  }
});

test("a session ended elsewhere closes the page at the next action, with nothing left on screen", async ({ page, browser }) => {
  await signIn(page, "employee-a");
  await expect(page.getByText("user-employee-a")).toBeVisible();
  const other = await newPerson(browser, "employee-a");
  await other.getByRole("link", { name: "Sessions" }).click();
  await other.getByRole("button", { name: "Sign out all other sessions" }).click();
  await expect(other.getByRole("status")).toContainText("Ended");
  await other.context().close();
  // The next request of any kind (here: opening Sessions) finds the session ended; the page does
  // not wait for its 20-second status check.
  await page.getByRole("link", { name: "Sessions" }).first().click();
  await expect(page.getByText("Your session has ended. Sign in again.")).toBeVisible({ timeout: 5_000 });
  await expect(page.getByText("user-employee-a")).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
});

test("a dropped connection shows Offline and recovers when the network returns", async ({ page }) => {
  await signIn(page, "employee-a");
  await expect(page.getByText("user-employee-a")).toBeVisible(); // loaded before the network goes
  await page.context().setOffline(true);
  await page.evaluate(() => window.dispatchEvent(new Event("offline")));
  await expect(page.getByText("Offline: showing what was last loaded")).toBeVisible();
  await expect(page.getByText("user-employee-a")).toBeVisible(); // what was loaded stays readable
  await page.context().setOffline(false);
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByText("Offline: showing what was last loaded")).toHaveCount(0, { timeout: 10_000 });
});

test("a connection lost while the page loads recovers without a reload", async ({ page }) => {
  await signIn(page, "employee-a");
  await expect(page.getByText("user-employee-a")).toBeVisible();
  await page.route("**/api/v1/session", (route) => route.abort("internetdisconnected"));
  await page.reload();
  await expect(page.getByText("The Spark cannot be reached.", { exact: false })).toBeVisible();
  await page.unroute("**/api/v1/session");
  await page.evaluate(() => window.dispatchEvent(new Event("online")));
  await expect(page.getByText("user-employee-a")).toBeVisible();
});

test("a message whose reply was lost is sent again without starting a second job", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Message").fill("Synthetic: summarise my fruit once");
  // The request reaches the Spark and is answered, but the browser never sees the reply.
  await page.route("**/messages", async (route) => {
    await route.fetch();
    await route.abort("connectionreset");
  });
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("The Spark cannot be reached")).toBeVisible();
  await expect(page.getByLabel("Message")).toHaveValue("Synthetic: summarise my fruit once"); // kept
  await page.unroute("**/messages");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("article", { name: "Answer" })).toHaveCount(1, { timeout: 30_000 });
  const conversation = /#\/chat\/([0-9a-f-]{36})$/.exec(page.url())?.[1] ?? "";
  const roles = await page.evaluate(async (id) => {
    const shown = (await (await fetch(`api/v1/conversations/${id}`)).json()) as { messages: { role: string }[] };
    return shown.messages.map((m) => m.role);
  }, conversation);
  expect(roles).toEqual(["user", "assistant"]);
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).click();
});

test("an answer whose model is still loading says so instead of looking stuck", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Message").fill("Synthetic: a question for a cold model");
  await page.route("**/answers/*", async (route) => {
    const response = await route.fetch();
    const answer = (await response.json()) as Record<string, unknown>;
    delete answer.result;
    await route.fulfill({ response, json: { ...answer, state: "running", waiting_for: "model_start" } });
  });
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByText("Starting the model, this can take a few minutes")).toBeVisible();
  await page.unroute("**/answers/*");
  await expect(page.getByText("Starting the model")).toBeHidden({ timeout: 30_000 });
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).click();
});

// --- A1 voice (ADR-0050) ---------------------------------------------------------------------

test("a person talks, sees their words sent as a message, hears the answer and stops the session", async ({ page }) => {
  // Count what the page opens and plays; Chromium's fake microphone supplies the sound.
  await page.addInitScript(() => {
    const w = window as unknown as { mics: MediaStreamTrack[]; played: number };
    w.mics = [];
    w.played = 0;
    const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
    navigator.mediaDevices.getUserMedia = async (c) => {
      const stream = await open(c);
      w.mics.push(...stream.getTracks());
      return stream;
    };
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (...a: Parameters<typeof start>) {
      if (!(this.context instanceof OfflineAudioContext)) w.played += 1;
      return start.apply(this, a);
    };
  });
  const mics = () => page.evaluate(() => (window as unknown as { mics: MediaStreamTrack[] }).mics.map((t) => `${t.kind} ${t.readyState}`));
  const played = () => page.evaluate(() => (window as unknown as { played: number }).played);
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Voice session length").selectOption("2");
  await page.getByRole("button", { name: "Start voice" }).click();
  await expect(page.getByRole("button", { name: "Talk", exact: true })).toBeVisible({ timeout: 20_000 });
  const indicator = page.getByRole("group", { name: "Voice session" });
  await expect(indicator).toContainText(/Voice [01]:\d\d/);
  expect(await mics()).toEqual([]); // starting a session opens no microphone

  await page.getByRole("button", { name: "Talk", exact: true }).click();
  await expect(page.getByText("Microphone on", { exact: false })).toBeVisible();
  expect(await mics()).toEqual(["audio live"]);
  await page.waitForTimeout(1200);
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect.poll(mics).toEqual(["audio ended"]);
  await expect(page.getByText("Synthetic: summarise my fruit").last()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("article", { name: "Answer" }).getByRole("heading", { name: "Synthetic summary" })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Stop speaking" })).toBeVisible({ timeout: 15_000 });
  expect(await played()).toBeGreaterThanOrEqual(1); // one sound for each part of the answer

  // Talking interrupts the answer. Unchecked, the words wait in the box for the person.
  await page.getByRole("button", { name: "Talk", exact: true }).click();
  await expect(page.getByRole("button", { name: "Stop speaking" })).toHaveCount(0);
  await expect(page.getByText("Microphone on", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Discard" }).click();
  await expect.poll(mics).toEqual(["audio ended", "audio ended"]);
  await page.getByLabel("Send my words right away").uncheck();
  await page.getByRole("button", { name: "Talk", exact: true }).click();
  await page.waitForTimeout(1000);
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect(page.getByLabel("Message")).toHaveValue("Synthetic: summarise my fruit");
  await expect(page.getByRole("article", { name: "Answer" })).toHaveCount(1); // nothing was sent

  // Leaving the page turns the microphone off at once.
  await page.getByRole("button", { name: "Talk", exact: true }).click();
  await expect(page.getByText("Microphone on", { exact: false })).toBeVisible();
  await page.evaluate(() => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "hidden" });
    document.dispatchEvent(new Event("visibilitychange"));
  });
  await expect.poll(async () => (await mics()).at(-1)).toBe("audio ended");
  await page.evaluate(() => {
    delete (document as unknown as { visibilityState?: string }).visibilityState;
    document.dispatchEvent(new Event("visibilitychange"));
  });

  // The indicator is on every screen, and stops the session from there.
  await page.goto(`${base()}/#/home`);
  await expect(indicator).toBeVisible();
  await indicator.getByRole("button", { name: "Stop" }).click();
  await expect(indicator).toHaveCount(0, { timeout: 15_000 });
  const stored = await page.evaluate(() => [window.localStorage.length, window.sessionStorage.length]);
  expect(stored).toEqual([0, 0]);
});

test("an answer is cut into parts: nothing lost, soon to start, and each made while the ones before it play", () => {
  const rain = "Rain begins when the sun warms the sea, and water rises into the air as vapour. High above the ground the air is colder, so the vapour turns into very small drops. ";
  for (const text of [rain.repeat(9), "It rains. ".repeat(60), "word, ".repeat(100), "x".repeat(900), "Yes."]) {
    const words = spoken(text);
    const made = parts(words);
    expect(made.join(" ").replaceAll(" ", "")).toBe(words.replaceAll(" ", ""));
    expect(Math.max(...made.map((p) => p.length))).toBeLessThanOrEqual(MOST + 80);
    expect(made[0]?.length ?? 0).toBeLessThanOrEqual(180);
    let waiting = playing(made[0]?.length ?? 0);
    for (const part of made.slice(1)) {
      expect(waiting - making(part.length)).toBeGreaterThan(-0.1); // no silence between two parts
      waiting += playing(part.length) - making(part.length);
    }
  }
  expect(parts(spoken(rain.repeat(9))).length).toBeLessThan(12); // parts grow, so few are needed
  expect(parts("Dr. Smith measured it, e.g. in 1999, for a very long time in a small room by the sea. " + rain)[0]).toMatch(/^Dr\. Smith .* sea\.$/);
  expect(parts("")).toEqual([]);
  expect(spoken("# Rain\n\n1. **Vapour** rises\n2. It cools.\n- `clouds` form\n\nDone")).toBe("Rain. Vapour rises. It cools. clouds form. Done");
});

test("a long answer starts to play before all of it is made, and talking over it loses no words", async ({ page }) => {
  const sentence = "Synthetic rain falls on the synthetic roof of the house by the sea, all day and all night. ";
  const asked: string[] = [];
  const held: (() => void)[] = [];
  let hold = true;
  let listens = 0;
  await page.addInitScript(() => {
    const w = window as unknown as { played: number };
    w.played = 0;
    const start = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (...a: Parameters<typeof start>) {
      if (!(this.context instanceof OfflineAudioContext)) w.played += 1;
      return start.apply(this, a);
    };
  });
  const played = () => page.evaluate(() => (window as unknown as { played: number }).played);
  await signIn(page, "employee-a");
  // The answer comes from its own address, or with the reply when an earlier one is reused.
  type Answer = { result?: { text?: string } };
  await page.route(/\/(answers\/[^/]+(\/run)?|messages)$/, async (route) => {
    const reply = await route.fetch();
    const body = (await reply.json()) as Answer & { answer?: Answer };
    const answer = body.answer ?? body;
    if (answer.result?.text !== undefined) answer.result.text = sentence.repeat(8);
    await route.fulfill({ response: reply, json: body });
  });
  await page.route("**/voice/*/speak", async (route) => {
    asked.push((route.request().postDataJSON() as { text: string }).text);
    if (hold && asked.length > 1) await new Promise<void>((go) => held.push(go));
    await route.continue();
  });
  page.on("request", (r) => { if (r.url().endsWith("/listen")) listens += 1; });

  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Voice session length").selectOption("2");
  await page.getByRole("button", { name: "Start voice" }).click();
  const talk = page.getByRole("button", { name: "Talk", exact: true });
  await expect(talk).toBeVisible({ timeout: 20_000 });
  await talk.click();
  await page.waitForTimeout(1000);
  await page.getByRole("button", { name: "Done talking" }).click();

  // The first part plays while the second is still being made.
  await expect(page.getByRole("button", { name: "Stop speaking" })).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => asked.length).toBe(2);
  expect(await played()).toBe(1);
  expect(asked[0]).toBe(sentence.trim());

  // Talking over it: the words wait for the part that is being made, and arrive.
  expect(listens).toBe(1);
  await page.getByLabel("Send my words right away").uncheck();
  await talk.click();
  await page.waitForTimeout(1000);
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect(page.getByText("Writing down what you said")).toBeVisible();
  await page.waitForTimeout(500);
  expect(listens).toBe(1); // one thing at a time
  hold = false;
  held.forEach((go) => go());
  await expect(page.getByLabel("Message")).toHaveValue("Synthetic: summarise my fruit");
  expect(listens).toBe(2);
  expect(asked.length).toBe(2); // an interrupted answer asks for no more parts
  expect(await played()).toBe(1);

  // Left alone, every part of an answer is read, one request at a time and in order.
  asked.length = 0;
  await page.getByLabel("Message").fill("");
  await page.getByLabel("Send my words right away").check();
  await talk.click();
  await page.waitForTimeout(1000);
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect.poll(() => asked.join(" "), { timeout: 30_000 }).toBe(sentence.repeat(8).trim());
  expect(asked.length).toBeGreaterThan(2);
  await expect.poll(played).toBe(1 + asked.length);
  await page.getByRole("button", { name: "Stop speaking" }).click();
  await expect(page.getByRole("button", { name: "Stop speaking" })).toHaveCount(0);
  await page.getByRole("group", { name: "Voice session" }).getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("group", { name: "Voice session" })).toHaveCount(0, { timeout: 15_000 });
});

test("words appear while someone talks, and a finished job is announced after the answer", async ({ page }) => {
  let listens = 0;
  let state = "running";
  const said: string[] = [];
  const held: (() => void)[] = [];
  await page.route("**/tools/list_my_jobs", async (route) => {
    const reply = await route.fetch();
    const body = (await reply.json()) as { jobs: Record<string, unknown>[] };
    const now = new Date().toISOString();
    body.jobs.unshift({ job_id: "job-00000000000000000000000000000001", tool: "analyze_video", state, created_at: now, updated_at: now, attempts: 1, error_code: null });
    await route.fulfill({ response: reply, json: body });
  });
  await page.route("**/voice/*/speak", async (route) => {
    said.push((route.request().postDataJSON() as { text: string }).text);
    if (said.length === 1) await new Promise<void>((go) => held.push(go)); // the answer is being made
    await route.continue();
  });
  page.on("request", (r) => { if (r.url().endsWith("/listen")) listens += 1; });
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("Voice session length").selectOption("2");
  await page.getByRole("button", { name: "Start voice" }).click();
  const talk = page.getByRole("button", { name: "Talk", exact: true });
  await expect(talk).toBeVisible({ timeout: 20_000 });

  // Off unless chosen: nothing is sent before "Done talking".
  const early = page.getByLabel("Your words so far");
  await talk.click();
  await page.waitForTimeout(2500);
  expect(listens).toBe(0);
  await page.getByRole("button", { name: "Discard" }).click();

  await page.getByLabel("Show my words while I talk").check();
  await talk.click();
  await expect(early).toContainText("Synthetic: summarise my fruit", { timeout: 10_000 });
  await expect(page.getByText("Microphone on", { exact: false })).toBeVisible(); // still recording
  await expect(page.getByLabel("Message")).toHaveValue(""); // a first reading is never sent
  await expect(page.getByRole("article", { name: "Answer" })).toHaveCount(0);
  await page.getByRole("button", { name: "Done talking" }).click();
  await expect(page.getByText("Synthetic: summarise my fruit").last()).toBeVisible({ timeout: 15_000 });
  await expect(early).toHaveCount(0);

  // The job ends while the answer is being turned into sound: the answer is heard first.
  await expect.poll(() => said.length, { timeout: 30_000 }).toBe(1);
  const after = listens; // the words were written down before they were sent and answered
  state = "succeeded";
  await page.evaluate(() => document.dispatchEvent(new Event("visibilitychange")));
  await page.waitForTimeout(1000);
  expect(said).toHaveLength(1);
  held.forEach((go) => go());
  const notice = "One of your jobs has finished. You can see it on the Automation screen.";
  await expect.poll(() => said.at(-1), { timeout: 30_000 }).toBe(notice);
  expect(said.filter((text) => text === notice)).toHaveLength(1);
  expect(listens).toBe(after); // nothing listens once the microphone is off
  await page.getByRole("group", { name: "Voice session" }).getByRole("button", { name: "Stop" }).click();
  await expect(page.getByRole("group", { name: "Voice session" })).toHaveCount(0, { timeout: 15_000 });
});

test("a sound file is converted here, written down, and a text is read aloud into a private file", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Studio" }).click();
  // One second of an 8 kHz two-channel WAV with a name hidden in it.
  const sound = Buffer.alloc(32_000);
  for (let i = 0; i < 16_000; i++) sound.writeInt16LE(Math.round(6000 * Math.sin(i / 9)), i * 2);
  const head = Buffer.alloc(44);
  head.write("RIFF", 0); head.writeUInt32LE(36 + sound.length + 16, 4); head.write("WAVEfmt ", 8);
  head.writeUInt32LE(16, 16); head.writeUInt16LE(1, 20); head.writeUInt16LE(2, 22); head.writeUInt32LE(8000, 24);
  head.writeUInt32LE(32_000, 28); head.writeUInt16LE(4, 32); head.writeUInt16LE(16, 34); head.write("data", 36); head.writeUInt32LE(sound.length, 40);
  const name = Buffer.from("LIST\x08\0\0\0JaneDoe\0", "latin1");
  await page.locator("input[type=file]").first().setInputFiles({ name: "note.wav", mimeType: "audio/wav", buffer: Buffer.concat([head, sound, name]) });
  await expect(page.getByText("Stored note.wav.")).toBeVisible({ timeout: 15_000 });
  await page.getByRole("button", { name: "Write down" }).first().click();
  await expect(page.getByText("A local model wrote down this recording", { exact: false })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Synthetic: summarise my fruit")).toBeVisible();
  await page.locator("input[type=file]").first().setInputFiles({ name: "broken.mp3", mimeType: "audio/mpeg", buffer: Buffer.from("not sound") });
  await expect(page.getByText("This browser cannot read that sound file.")).toBeVisible();

  await page.getByLabel("Text to read aloud").fill("The meeting is on Tuesday.");
  await page.getByRole("button", { name: "Make sound file" }).click();
  await expect(page.getByText("Made 3 seconds of sound", { exact: false })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText("Sound", { exact: true }).first()).toBeVisible();
  page.on("dialog", (d) => void d.accept());
  while (await page.getByRole("button", { name: "Delete" }).count() > 0) {
    const before = await page.getByRole("button", { name: "Delete" }).count();
    await page.getByRole("button", { name: "Delete" }).first().click();
    await expect(page.getByRole("button", { name: "Delete" })).toHaveCount(before - 1);
  }
});

test("a stored video is looked at, and a part of it becomes a new private file", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Knowledge" }).click();
  await page.locator("input[type=file]").first().setInputFiles({ name: "clip.mov", mimeType: "video/quicktime", buffer: readFileSync("tests/clip.mp4") });
  await expect(page.getByText("Stored clip.mov, without its place and other hidden details.")).toBeVisible({ timeout: 20_000 });
  const video = page.getByRole("group", { name: "Video", exact: true });
  await video.getByLabel("Question about the video").fill("What is shown?");
  await video.getByRole("button", { name: "Look at it" }).click();
  await expect(video.getByRole("list", { name: "Moments" }).getByRole("listitem")).toHaveCount(6, { timeout: 40_000 });
  await expect(video.getByText("Synthetic: a coloured test card.").first()).toBeVisible();
  await expect(video.getByText("Words heard:")).toBeVisible();
  await expect(video.getByText("It can be wrong", { exact: false })).toBeVisible();

  await video.getByLabel("To", { exact: true }).fill("0:00");
  await video.getByRole("button", { name: "Save as new file" }).click();
  await expect(video.getByText("Write times like 1:05", { exact: false })).toBeVisible();
  await video.getByLabel("To", { exact: true }).fill("0:01");
  await video.getByRole("button", { name: "Save as new file" }).click();
  await expect(video.getByText("Saved as a new private file (0:01).")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Video", { exact: true })).toHaveCount(2);

  await page.locator("input[type=file]").first().setInputFiles({ name: "fake.mp4", mimeType: "video/mp4", buffer: Buffer.from("not a video") });
  await expect(page.getByText("This video cannot be used", { exact: false })).toBeVisible({ timeout: 20_000 });
  page.on("dialog", (d) => void d.accept());
  while (await page.getByRole("button", { name: "Delete" }).count() > 0) {
    const before = await page.getByRole("button", { name: "Delete" }).count();
    await page.getByRole("button", { name: "Delete" }).first().click();
    await expect(page.getByRole("button", { name: "Delete" })).toHaveCount(before - 1);
  }
});

// --- defects found in the review of 2026-12-31 --------------------------------------------------

/** Every API request the page makes from now on, with whether it says the page made it by itself. */
function watch(page: Page): { path: string; background: boolean }[] {
  const seen: { path: string; background: boolean }[] = [];
  page.on("request", (r) => {
    const path = r.url().split("/workspace/api/v1/")[1];
    if (path !== undefined) seen.push({ path, background: r.headers()["x-pel-background"] === "1" });
  });
  return seen;
}

/** Let the page's timers run ahead until something is shown (needs page.clock.install()). */
async function ahead(page: Page, shown: ReturnType<Page["getByText"]>): Promise<void> {
  await expect(async () => {
    await page.clock.fastForward(31_000);
    await expect(shown).toBeVisible({ timeout: 400 });
  }).toPass({ timeout: 25_000 });
}

test("a picture is stored under the label the person chose, L3 included", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Knowledge" }).click();
  const input = page.locator("input[type=file]").first();
  for (const label of ["L3", "L1"]) {
    await page.getByLabel("Label", { exact: true }).selectOption(label);
    const answered = page.waitForResponse((r) => r.url().endsWith("/tools/store_artifact"));
    await input.setInputFiles({ name: "page.jpg", mimeType: "image/jpeg", buffer: readFileSync("tests/page.jpg") });
    const stored = await answered;
    expect((stored.request().postDataJSON() as { label: string }).label).toBe(label);
    const kept = (await stored.json()) as { artifact_id: string; label: string };
    expect(kept.label).toBe(label); // and the Spark kept it
    const file = page.getByRole("listitem").filter({ hasText: shortId(kept.artifact_id) });
    await expect(file).toContainText(label);
    await expect(file.getByRole("button", { name: "Read text" })).toHaveCount(label === "L3" ? 0 : 1);
    // Choosing the same file again has to be a change too, so the field is empty again.
    expect(await input.evaluate((e) => (e as HTMLInputElement).value)).toBe("");
    page.once("dialog", (d) => void d.accept());
    await file.getByRole("button", { name: "Delete" }).click();
    await expect(file).toHaveCount(0);
  }
});

test("a sign-out the Spark did not confirm is said to be open, and trying again ends it", async ({ page }) => {
  await signIn(page, "employee-a");
  await expect(page.getByText("user-employee-a")).toBeVisible();
  let how: "lost" | "error" | "unclear" | "real" = "lost";
  await page.route("**/auth/logout", (route) => {
    if (how === "lost") return route.abort("connectionreset");
    if (how === "error") return route.fulfill({ status: 503, json: { error: "unavailable" } });
    if (how === "unclear") return route.fulfill({ status: 200, json: {} });
    return route.continue();
  });
  const unconfirmed = page.getByRole("heading", { name: "Sign-out not confirmed" });
  const attempts = watchPath(page, "/auth/logout");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(unconfirmed).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("Your session may still be open");
  await expect(page.getByText("user-employee-a")).toHaveCount(0); // private content is gone at once
  await expect(page.getByRole("link", { name: "Sign in" })).toHaveCount(0);
  expect(await page.evaluate(async () => (await fetch("api/v1/session")).status)).toBe(200); // it is true
  for (const next of ["error", "unclear"] as const) {
    how = next;
    const before = attempts.length;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect.poll(() => attempts.length).toBe(before + 1);
    await expect(unconfirmed).toBeVisible();
  }
  how = "real"; // the page still has the CSRF token this needs
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
  expect(await page.evaluate(async () => (await fetch("api/v1/session")).status)).toBe(401);
});

function watchPath(page: Page, ending: string): string[] {
  const seen: string[] = [];
  page.on("request", (r) => { if (r.url().endsWith(ending)) seen.push(r.url()); });
  return seen;
}

test("signing out of a session that has already ended is a sign-out", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.route("**/auth/logout", (route) => route.fulfill({ status: 401, json: { error: "sign_in_required" } }));
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();
});

test("what the page asks by itself says so, and what a person does never does", async ({ page }) => {
  await page.clock.install();
  const now = new Date().toISOString();
  await page.route("**/tools/list_my_jobs", (route) => route.fulfill({ json: { jobs: [
    { job_id: "job-00000000000000000000000000000002", tool: "start_vision_session", state: "running", created_at: now, updated_at: now, attempts: 1, error_code: null },
  ] } }));
  await page.route("**/tools/get_vision_observations", (route) => route.fulfill({ json: {
    session_id: "job-00000000000000000000000000000002", state: "running", seconds_left: 500, observations: [] } }));
  await page.route("**/tools/stop_vision_session", (route) => route.fulfill({ json: { state: "cancel_requested" } }));
  await signIn(page, "employee-a");
  await expect(page.getByRole("group", { name: "Live camera session" })).toBeVisible();
  await page.goto(`${base()}/#/live`);
  await expect(page.getByRole("heading", { name: "Live session" })).toBeVisible();

  const seen = watch(page);
  const polled = ["status", "tools/list_my_jobs", "tools/get_vision_observations"];
  for (const path of polled)
    await expect(async () => {
      await page.clock.fastForward(21_000);
      expect(seen.map((r) => r.path)).toContain(path);
    }).toPass({ timeout: 10_000 });
  expect(seen.filter((r) => !r.background)).toEqual([]); // nobody touched the page

  seen.length = 0;
  await page.getByRole("button", { name: "Stop session" }).click();
  await expect.poll(() => seen.find((r) => r.path === "tools/stop_vision_session")).toEqual({ path: "tools/stop_vision_session", background: false });
  await page.getByRole("navigation", { name: "Workspace", exact: true }).getByRole("link", { name: "Models" }).click();
  await expect.poll(() => seen.find((r) => r.path === "models")).toEqual({ path: "models", background: false });
});

test("a workflow preview names each step, its permission, its approval and what stands in for it", async ({ page }) => {
  await signIn(page, "analyst-a");
  await page.getByRole("link", { name: "Automation" }).click();
  await page.getByLabel("Workflow", { exact: true }).selectOption("department_brief_reviewed_v1");
  await page.getByLabel("department").fill("sales");
  await page.getByLabel("topic").fill("Synthetic preview topic");
  await page.getByRole("button", { name: "Preview" }).click();
  const steps = page.getByRole("list", { name: "Steps" }).getByRole("listitem");
  await expect(steps).toHaveCount(4);
  await expect(steps.nth(0)).toContainText("compute_privately");
  await expect(steps.nth(0)).toContainText("you may use it");
  await expect(steps.nth(2)).toContainText("generate_text");
  await expect(steps.nth(2)).toContainText("needs the owner's approval");
  await expect(steps.nth(2)).toContainText("If it cannot run: format_text");
  await expect(steps.nth(3)).toContainText("Runs only in place of generate_text");

  await page.route("**/tools/validate_workflow", (route) => route.fulfill({ json: {
    workflow: "department_brief_reviewed_v1", valid: false, approval: "not_needed",
    problems: [{ code: "step_not_permitted", node: "one", input: null }],
    steps: [{ node: "one", tool: "search_documents", permitted: false, application: "unavailable", fallback: null, needs_approval: false }],
  } }));
  await page.getByRole("button", { name: "Preview" }).click();
  await expect(steps).toHaveCount(1);
  await expect(steps.first()).toContainText("not permitted");
  await expect(steps.first()).toContainText("its model cannot run now");
  await expect(steps.first()).not.toContainText("approval");
});

const JOB = "job-00000000000000000000000000000003";
const PICTURE = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAIAAABLbSncAAAAEUlEQVR4nGM4UaGBFTEMLQkAUtVaAV8W4QQAAAAASUVORK5CYII="; // 8 by 8, one colour

/** Automation with a job tool that never reaches the Spark; ``status`` answers each question. */
async function runs(page: Page, status: (n: number) => { lost?: true; code?: number; json?: unknown }): Promise<{ started: () => number }> {
  let started = 0;
  let asked = 0;
  await page.clock.install();
  await page.route("**/tools/run_workflow", (route) => { started += 1; return route.fulfill({ json: { job_id: JOB, state: "queued" } }); });
  await page.route("**/tools/get_job_status", (route) => {
    const answer = status((asked += 1));
    if (answer.lost) return route.abort("connectionreset");
    return route.fulfill({ status: answer.code ?? 200, json: answer.json ?? { error: "unavailable" } });
  });
  await signIn(page, "analyst-a");
  await page.getByRole("link", { name: "Automation" }).click();
  await expect(page.getByLabel("Workflow", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Run workflow" }).click();
  await expect(page.getByRole("button", { name: "queued…" })).toBeVisible();
  return { started: () => started };
}

test("a job survives lost, busy and failing answers, and its result still arrives", async ({ page }) => {
  let results = 0;
  await page.route("**/tools/get_job_result", (route) => {
    results += 1;
    return results === 1 ? route.fulfill({ status: 503, json: { error: "backend_unhealthy" } })
      : route.fulfill({ json: { job_id: JOB, state: "succeeded", result: { brief: "Synthetic brief that arrived" } } });
  });
  let better = false;
  const seen = watch(page);
  const job = await runs(page, (n) => {
    if (n === 1) return { lost: true };
    if (n === 2) return { code: 429, json: { error: "rate_limited" } };
    if (!better) return { code: 503 };
    return { json: { job_id: JOB, state: n % 2 ? "running" : "succeeded" } };
  });
  await ahead(page, page.getByRole("button", { name: "Connection problem, trying again…" }));
  better = true;
  await ahead(page, page.getByText("Synthetic brief that arrived"));
  expect(results).toBe(2);
  expect(job.started()).toBe(1); // asked again, never started again
  const following = seen.filter((r) => /get_job_(status|result)$/.test(r.path));
  expect(following.length).toBeGreaterThan(3);
  expect(following.every((r) => r.background)).toBe(true);
  expect(seen.filter((r) => r.path === "tools/run_workflow")).toEqual([{ path: "tools/run_workflow", background: false }]);
});

test("a refused question about a job, or a long silence, says where the job may be found", async ({ page }) => {
  let silent = false;
  await runs(page, () => (silent ? { lost: true } : { code: 404, json: { error: "not_found" } }));
  const where = page.getByText("The job may still be running: look for it under Job history", { exact: false });
  await ahead(page, where);
  silent = true;
  await page.getByRole("button", { name: "Run workflow" }).click();
  await expect(where).toHaveCount(0);
  await ahead(page, page.getByRole("button", { name: "Connection problem, trying again…" }));
  await expect(where).toHaveCount(0); // half a minute of silence is not the end of it
  await expect(async () => {
    await page.clock.fastForward(4 * 60_000);
    await expect(page.getByText("The Spark did not answer.", { exact: false })).toBeVisible({ timeout: 400 });
  }).toPass({ timeout: 25_000 });
  await expect(where).toBeVisible();
  await expect(page.getByRole("button", { name: "Run workflow" })).toBeEnabled();
});

test("one lost answer does not take a running browser session off the screen", async ({ page }) => {
  await page.clock.install();
  let lost = false;
  await page.route("**/tools/execute_browser_task", (route) => route.fulfill({ json: { session_id: JOB, state: "queued" } }));
  await page.route("**/tools/get_computer_session", (route) => (lost ? route.abort("connectionreset") : route.fulfill({ json: {
    session_id: JOB, state: "running", error_code: null, result: null,
    progress: { target: "synthetic", simulated: true, step: 2, max_steps: 9, seconds_left: 300, waiting: null, actions: [], screenshots: [] },
  } })));
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Automation" }).click();
  await page.getByLabel("Browser task").fill("Read the synthetic policy");
  await page.getByRole("button", { name: "Start browser task" }).click();
  const session = page.getByLabel("Browser session");
  await expect(session.getByText("step 2 of 9")).toBeVisible();
  lost = true;
  const trouble = page.getByText("Connection problem, trying again", { exact: false });
  await ahead(page, trouble);
  await expect(session.getByText("step 2 of 9")).toBeVisible();
  await expect(page.getByRole("button", { name: "Stop session" })).toBeVisible();
  lost = false;
  await expect(async () => {
    await page.clock.fastForward(31_000);
    await expect(trouble).toHaveCount(0, { timeout: 400 });
  }).toPass({ timeout: 25_000 });
  await expect(session.getByText("step 2 of 9")).toBeVisible();
});

test("a new picture can start a video at once, and a deleted one no longer can", async ({ page }) => {
  // The browser harness has no video model: the two tools are added to what the page is told.
  await page.route("**/api/v1/capabilities", async (route) => {
    const reply = await route.fetch();
    const body = (await reply.json()) as { tools: Record<string, unknown>[] };
    for (const name of ["generate_video", "generate_video_from_image"])
      body.tools.push({ name, description: "Synthetic", group: "video", kind: "write", destructive: false });
    await route.fulfill({ response: reply, json: body });
  });
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Studio" }).click();
  const start = page.getByLabel("Start image");
  await expect(start).toBeVisible();
  const png = "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAEElEQVR4nGM4IScHRAwQCgAfJgQRoo8irwAAAABJRU5ErkJggg==";
  const answered = page.waitForResponse((r) => r.url().endsWith("/tools/store_artifact"));
  await page.locator("input[type=file]").first().setInputFiles({ name: "red.png", mimeType: "image/png", buffer: Buffer.from(png, "base64") });
  const id = ((await (await answered).json()) as { artifact_id: string }).artifact_id;
  await expect(start.locator("option", { hasText: shortId(id) })).toHaveCount(1);
  await start.selectOption(id);
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("listitem").filter({ hasText: shortId(id) }).getByRole("button", { name: "Delete" }).click();
  await expect(start.locator("option", { hasText: shortId(id) })).toHaveCount(0);
  await expect(start).toHaveValue("");
});

test("older messages load above what is on the screen, once each, until none are left", async ({ page }) => {
  const all = Array.from({ length: 130 }, (_, i) => ({
    id: `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`, seq: i + 1, role: "user", mode: "auto",
    created_at: "2026-12-31T10:00:00+00:00", body: `Synthetic message ${i + 1}`,
  }));
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.route(/\/conversations\/[0-9a-f-]{36}(\?before=\d+)?$/, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const url = new URL(route.request().url());
    const before = Number(url.searchParams.get("before") ?? 131);
    // One message too many on purpose: what is already on the screen must not appear twice.
    const window = all.filter((m) => m.seq < before).slice(-60);
    const extra = before < 131 ? all.filter((m) => m.seq === before) : [];
    return route.fulfill({ json: {
      id: url.pathname.split("/").at(-1), title: "Synthetic long talk", project_id: null,
      messages: [...window, ...extra], earlier: Math.max(0, before - 1 - 60),
    } });
  });
  await page.getByRole("button", { name: "New conversation" }).click();
  const shown = page.locator("[data-message]");
  const older = page.getByRole("button", { name: "Show older messages" });
  await expect(page.getByText("70 earlier messages are not shown.")).toBeVisible();
  await expect(shown).toHaveCount(60);
  for (const [first, total] of [[71, 120], [11, 130]] as const) {
    const reading = shown.filter({ hasText: new RegExp(`Synthetic message ${first}(?!\\d)`) });
    await older.scrollIntoViewIfNeeded();
    const was = (await reading.boundingBox())?.y ?? -1;
    await older.click();
    await expect(shown).toHaveCount(total);
    await expect.poll(async () => Math.abs(((await reading.boundingBox())?.y ?? -999) - was)).toBeLessThan(4);
  }
  await expect(older).toHaveCount(0);
  await expect(page.getByText("not shown", { exact: false })).toHaveCount(0);
  const order = await shown.evaluateAll((all) => all.map((e) => Number(/message (\d+)/.exec(e.textContent ?? "")?.[1])));
  expect(order).toEqual(all.map((m) => m.seq));
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).first().click();
});

// --- every tool from the chat (ADR-0060) ------------------------------------------------------

async function newChat(page: Page): Promise<string> {
  await page.getByRole("button", { name: "New task" }).click();
  await page.waitForURL(/#\/chat\/[0-9a-f-]{36}$/);
  await expect(page.getByText("picks one of your", { exact: false })).toBeVisible();
  return /#\/chat\/([0-9a-f-]{36})$/.exec(page.url())?.[1] ?? "";
}

test("a question picks a tool: reading runs at once, a change waits for the person's click", async ({ page }) => {
  await signIn(page, "employee-a");
  const id = await newChat(page);
  await page.getByRole("list", { name: "Ideas" }).getByRole("button", { name: "What am I allowed to do here?" }).click();
  await page.getByRole("button", { name: "Send" }).click();
  const answers = page.getByRole("article", { name: "Answer" });
  await expect(answers.getByRole("group", { name: "Result" })).toContainText("user-employee-a", { timeout: 20_000 });
  await expect(answers).toHaveCount(1); // the suggestion gave way to the run
  await expect(page.getByRole("heading", { name: "What am I allowed to do here?" })).toBeVisible(); // its title
  const panel = page.getByRole("complementary", { name: "Execution" });
  await expect(panel).toContainText("Get my permissions");
  await expect(panel).toContainText("Allowed");

  const count = async () => ((await relay(page, "list_collections", {})).collections as unknown[]).length;
  const before = await count();
  await page.getByLabel("Message").fill("Please make a collection for my trips");
  await page.getByRole("button", { name: "Send" }).click();
  const card = page.getByRole("group", { name: "Confirm Create collection" });
  await expect(card.getByLabel("Name")).toHaveValue("Trips", { timeout: 20_000 });
  await expect(card).toContainText("Nothing has run yet.");
  expect(await count()).toBe(before);
  // the wrong way: the same run without the person's confirmation is refused by the Spark
  const refused = await page.evaluate(async (cid) => {
    const { csrf } = (await (await fetch("api/v1/session")).json()) as { csrf: string };
    const seen = (await (await fetch(`api/v1/conversations/${cid}`)).json()) as { messages: { id: string; proposal?: unknown }[] };
    const choice = seen.messages.find((m) => m.proposal && JSON.stringify(m.proposal).includes("create_collection"));
    const r = await fetch(`api/v1/answers/${choice?.id}/run`, { method: "POST", headers: { "Content-Type": "application/json", "X-PEL-CSRF": csrf },
      body: JSON.stringify({ tool: "create_collection", arguments: { name: "Trips" } }) });
    return [r.status, ((await r.json()) as { error: string }).error];
  }, id);
  expect(refused).toEqual([409, "confirmation_required"]);
  const name = `Synthetic trips ${Date.now()}`;
  await card.getByLabel("Name").fill(name);
  await card.getByRole("button", { name: "Run" }).click();
  await expect(card).toHaveCount(0);
  await expect(answers.last()).toContainText("Create collection");
  expect(await count()).toBe(before + 1);
  const made = ((await relay(page, "list_collections", {})).collections as { name: string; collection_id: string }[]).find((c) => c.name === name);
  await relay(page, "delete_collection", { collection_id: made?.collection_id });

  // opening the conversation again runs nothing: what was shown once is not stored
  await page.reload();
  await expect(page.getByText("This answer was shown once and is not stored").first()).toBeVisible();
  await page.getByRole("button", { name: "Delete" }).first().waitFor();
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).first().click();
});

test("any permitted tool runs from the Tools menu, with a form made from its own inputs", async ({ page }) => {
  await signIn(page, "employee-a");
  await newChat(page);
  await page.getByRole("button", { name: "Tools", exact: true }).click();
  const menu = page.getByRole("dialog", { name: "Use a tool" });
  const offered = await page.evaluate(async () => ((await (await fetch("api/v1/capabilities")).json()) as { tools: { name: string }[] }).tools.length);
  await expect(menu.getByRole("listitem")).toHaveCount(offered); // every tool this person may use
  await menu.getByLabel("Find a tool").fill("estimate resources");
  await menu.getByRole("button", { name: /Estimate job resources/ }).click();
  await menu.getByRole("button", { name: "Run" }).click();
  await expect(menu.getByRole("alert")).toContainText("needed"); // checked before anything is sent
  await menu.getByLabel("Tool", { exact: true }).selectOption("generate_text");
  await menu.getByRole("button", { name: "Run" }).click();
  await expect(menu).toHaveCount(0);
  await expect(page.getByText("Use the tool: Estimate job resources")).toBeVisible();
  await expect(page.getByRole("article", { name: "Answer" }).getByRole("group", { name: "Result" })).toBeVisible();
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).first().click();
});

test("a suggestion for a tool that does not exist becomes an ordinary answer, and a file can be attached", async ({ page }) => {
  await signIn(page, "employee-a");
  await newChat(page);
  await page.getByLabel("File to attach").setInputFiles({ name: "trip [plan]=1.txt", mimeType: "text/plain", buffer: Buffer.from("Synthetic: the hotel limit is 180 euros.") });
  await expect(page.getByLabel("Attached files")).toContainText("trip", { timeout: 15_000 });
  await page.getByLabel("Message").fill("Please use no such tool on this");
  await page.getByRole("button", { name: "Send" }).click();
  await expect(page.getByRole("heading", { name: "Synthetic summary" })).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("[data-message]").first()).not.toContainText("art-");
  await expect(page.locator("[data-message]").first()).toContainText("trip");
  const files = (await relay(page, "list_artifacts", {})).artifacts as { artifact_id: string }[];
  await relay(page, "delete_artifact", { artifact_id: files[0]?.artifact_id });
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).first().click();
});

// --- the planned parts found missing on 2026-12-31 (ADR-0054 to ADR-0058) --------------------

/** Call a workspace tool as the signed-in person and, for a job, wait for its result. */
async function relay(page: Page, name: string, args: Record<string, unknown>): Promise<Record<string, unknown>> {
  return page.evaluate(async ({ name, args }) => {
    const { csrf } = (await (await fetch("api/v1/session")).json()) as { csrf: string };
    const call = async (tool: string, body: unknown): Promise<Record<string, unknown>> => (await (await fetch(`api/v1/tools/${tool}`, {
      method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json", "X-PEL-CSRF": csrf } })).json()) as Record<string, unknown>;
    let now = await call(name, args);
    if (typeof now.job_id !== "string") return now;
    const job_id = now.job_id;
    for (let i = 0; i < 80 && !["succeeded", "failed", "canceled", "timed_out"].includes(String(now.state)); i += 1) {
      await new Promise((r) => setTimeout(r, 250));
      now = await call("get_job_status", { job_id });
    }
    return (await call("get_job_result", { job_id })).result as Record<string, unknown>;
  }, { name, args });
}

async function document(page: Page, text: string): Promise<{ file: string; id: string }> {
  const stored = await relay(page, "store_artifact", { media_type: "text/plain", content_base64: Buffer.from(text).toString("base64") });
  const made = await relay(page, "index_document", { artifact_id: stored.artifact_id, wait_seconds: 0 });
  return { file: String(stored.artifact_id), id: String(made.document_id) };
}

test("a collection is made, searched, summarised, compared and deleted, and its documents stay", async ({ page }) => {
  test.setTimeout(120_000);
  await signIn(page, "analyst-a");
  const now = await document(page, "Travel policy.\n\nThe hotel limit is 180 euros per night. Clause TR-12.");
  const old = await document(page, "Former travel policy.\n\nThe hotel limit is 150 euros per night.");
  try {
    await page.getByRole("link", { name: "Knowledge" }).click();
    const card = page.getByRole("region", { name: "Collections" });
    await card.getByRole("button", { name: "New collection" }).click();
    await card.getByLabel("Collection name").fill("Synthetic <i>trips</i>");
    for (const d of [now, old]) await card.getByRole("checkbox", { name: shortId(d.id) }).check();
    await card.getByRole("button", { name: "Save collection" }).click();
    await expect(card.getByRole("status")).toHaveText("Collection made.");
    await expect(card.getByRole("listitem")).toContainText("Synthetic <i>trips</i> 2 documents"); // text, not markup

    await page.getByLabel("Answer from").selectOption("search");
    await page.getByLabel("Search in").selectOption({ label: "Collection: Synthetic <i>trips</i>" });
    await page.getByLabel("Way of searching").selectOption("keyword");
    await page.getByLabel("Question", { exact: true }).fill("TR-12");
    await page.getByRole("button", { name: "Ask", exact: true }).click();
    await expect(page.getByText("Searched by words: you asked for it.")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("Clause TR-12", { exact: false })).toBeVisible();

    const reading = page.getByRole("region", { name: "Summarise or compare" });
    await expect(reading.getByRole("button", { name: "Summarise" })).toBeDisabled(); // nothing chosen yet
    await reading.getByRole("checkbox", { name: shortId(now.id) }).check();
    await reading.getByRole("button", { name: "Summarise" }).click();
    const summary = reading.getByRole("group", { name: "Summary" });
    await expect(summary).toContainText("The hotel limit is 180 euros per night. [1]", { timeout: 30_000 });
    await expect(summary).toContainText("1 point(s) were not supported by the passages they cited");
    await expect(summary).not.toContainText("999");
    await reading.getByLabel("What to do").selectOption("compare_documents");
    await expect(reading.getByRole("button", { name: "Compare" })).toBeDisabled(); // one is not enough
    await reading.getByLabel("Which documents").selectOption({ label: "Collection: Synthetic <i>trips</i>" });
    await reading.getByRole("button", { name: "Compare" }).click();
    await expect(reading.getByRole("group", { name: "Comparison" })).toBeVisible({ timeout: 30_000 });

    page.once("dialog", (d) => void d.accept());
    await card.getByRole("button", { name: "Delete" }).click();
    await expect(card.getByRole("status")).toContainText("Its documents are still here.");
    const left = (await relay(page, "list_documents", {})).documents as { document_id: string }[];
    expect(left.map((d) => d.document_id)).toEqual(expect.arrayContaining([now.id, old.id]));
  } finally {
    for (const d of [now, old]) {
      await relay(page, "delete_document", { document_id: d.id });
      await relay(page, "delete_artifact", { artifact_id: d.file });
    }
  }
});

test("a knowledge graph is deleted by itself and its document stays searchable", async ({ page }) => {
  await signIn(page, "analyst-a");
  const made = await document(page, "Synthetic report.\n\nMaria Lopez works for Acme Corp.");
  try {
    await relay(page, "build_knowledge_graph", { document_id: made.id, wait_seconds: 0 });
    await page.getByRole("link", { name: "Knowledge" }).click();
    const row = page.getByRole("listitem").filter({ hasText: shortId(made.id) }).filter({ has: page.getByRole("button", { name: "Rebuild graph" }) });
    page.once("dialog", (d) => void d.accept());
    await row.getByRole("button", { name: "Delete graph" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Graph deleted. The document is still searchable." })).toBeVisible();
    await expect(page.getByRole("listitem").filter({ hasText: shortId(made.id) }).getByRole("button", { name: "Build graph" })).toBeVisible();
    const graphs = (await relay(page, "query_knowledge_graph", {})).graphs as { document_id: string }[];
    expect(graphs.map((g) => g.document_id)).not.toContain(made.id);
  } finally {
    await relay(page, "delete_document", { document_id: made.id });
    await relay(page, "delete_artifact", { artifact_id: made.file });
  }
});

test("a text becomes fields, shown as a form, a table and JSON, never as markup", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Structured output" }).click();
  const card = page.getByRole("region", { name: "Structured output" });
  await card.getByLabel("Text", { exact: true }).fill("Invoice from Synthetic Oy: 42 euros, paid. Example Ltd: 7 euros.");
  await card.getByLabel("Field 1 name").fill("vendor");
  await card.getByRole("button", { name: "Add a field" }).click();
  await card.getByRole("button", { name: "Fill the fields" }).click();
  await expect(card.getByRole("status")).toContainText("Give each field a name"); // nothing was sent
  await card.getByLabel("Field 2 name").fill("total");
  await card.getByLabel("Field 2 type").selectOption("integer");
  await card.getByRole("button", { name: "Add a field" }).click();
  await card.getByLabel("Field 3 name").fill("paid");
  await card.getByLabel("Field 3 type").selectOption("boolean");
  await card.getByRole("listitem").nth(2).getByLabel("may be missing").check();
  await card.getByRole("button", { name: "Fill the fields" }).click();
  const result = card.getByRole("group", { name: "Result" });
  await expect(result.getByLabel("vendor")).toHaveValue("Synthetic <b>Oy</b>", { timeout: 30_000 });
  await expect(result.getByLabel("paid")).toHaveValue("yes");

  await card.getByLabel("The text holds several records with these fields").check();
  await card.getByRole("button", { name: "Fill the fields" }).click();
  await expect(result.getByRole("row")).toHaveCount(3, { timeout: 30_000 });
  await expect(result.getByRole("cell", { name: "Synthetic <b>Oy</b>" })).toBeVisible();
  expect(await result.locator("b").count()).toBe(0);
  await result.getByRole("button", { name: "JSON" }).click();
  await expect(result.locator("pre")).toContainText('"total": 7');

  // The Spark decides which shapes it accepts, whatever this page would write.
  await card.getByRole("button", { name: "Write the shape as JSON Schema" }).click();
  await card.getByLabel("JSON Schema").fill('{"type":"object","properties":{"a":{"$ref":"https://example.invalid/x"}}}');
  await card.getByRole("button", { name: "Fill the fields" }).click();
  await expect(card.getByRole("status")).toContainText("does not accept this shape");
});

test("the coder's test runs are shown as plain text with what was taken out", async ({ page }) => {
  // The harness has no planner, so no agent: the page is told of one, and nothing runs.
  await page.route("**/api/v1/capabilities", async (route) => {
    const sent = await route.fetch();
    const body = (await sent.json()) as { tools: Record<string, unknown>[] };
    const like = body.tools.find((t) => t.name === "run_workflow") ?? body.tools[0];
    return route.fulfill({ response: sent, json: { ...body, tools: [...body.tools, { ...like, name: "list_agents" }, { ...like, name: "run_agent" }] } });
  });
  await page.route("**/tools/list_agents", (route) => route.fulfill({ json: { agents: [
    { profile: "coder_v1", description: "Synthetic.", tools: ["run_tests"], max_turns: 5, max_seconds: 60, digest: "d" }] } }));
  const result = {
    profile: "coder_v1", answer: null, stopped: "finished", turns: 2, repository: "synthetic", change_status: null, change: null, steps: [],
    tests: { runs: 7, shown: [
      { step: "c1", outcome: "passed", tests_run: 3, failures: 0, errors: 0, output: null, cut: false, removed: 0 },
      { step: "c4", outcome: "failed", tests_run: 3, failures: 1, errors: 0, output: "<img src=x onerror=alert(1)> password = [secret removed]", cut: true, removed: 1 }] },
  };
  page.on("dialog", (d) => { throw new Error(`a script ran: ${d.message()}`); });
  await page.route("**/tools/run_agent", (route) => route.fulfill({ json: { job_id: JOB, state: "succeeded" } }));
  await page.route("**/tools/get_job_result", (route) => route.fulfill({ json: { job_id: JOB, state: "succeeded", result } }));
  await signIn(page, "analyst-a");
  await page.getByRole("link", { name: "Automation" }).click();
  await page.getByLabel("Goal").fill("Synthetic goal");
  await page.getByRole("button", { name: "Run agent" }).click();
  const tests = page.getByRole("group", { name: "Test runs" });
  await expect(tests).toContainText("the last 2 of 7");
  await expect(tests.locator("pre")).toHaveText("<img src=x onerror=alert(1)> password = [secret removed]");
  await expect(tests).toContainText("Only the end is shown. 1 part(s) that looked private were taken out.");
  await tests.getByText("c1:").click();
  await expect(tests).toContainText("its label does not allow it here");
  expect(await tests.locator("img").count()).toBe(0);
});

test("a picture made from the chat is shown inside the answer, in the same page", async ({ page, context }) => {
  await signIn(page, "employee-a");
  const stored = String((await relay(page, "store_artifact", { media_type: "image/png", content_base64: PICTURE })).artifact_id);
  await page.route("**/api/v1/answers/*", async (route) => { // the scripted stack makes no pictures: a stored one stands in
    const sent = await route.fetch();
    const body = (await sent.json()) as Record<string, unknown>;
    if (body.state !== "succeeded") return route.fulfill({ response: sent });
    return route.fulfill({ response: sent, json: { ...body, step: "run", tool: "generate_image", arguments: { prompt: "a cat on a wall" }, result: { artifact_id: stored, width: 8, height: 8, seed: 0 } } });
  });
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("How to answer").selectOption("text");
  await page.getByLabel("Message").fill("Synthetic: a picture please");
  await page.getByRole("button", { name: "Send" }).click();
  const picture = page.getByRole("article", { name: "Answer" }).getByRole("img", { name: "Picture: a cat on a wall" });
  await expect(picture).toBeVisible({ timeout: 30_000 });
  await expect.poll(() => picture.evaluate((i: HTMLImageElement) => i.naturalWidth)).toBeGreaterThan(0); // really loaded, past the page's own rules
  expect(context.pages()).toHaveLength(1);
  await relay(page, "delete_artifact", { artifact_id: stored });
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).first().click();
});

test("an answer appears while it is written, as text only, and a refusal takes it away", async ({ page }) => {
  // The scripted model answers at once, so the page is told of one that is still writing.
  let asked = 0;
  let refused = false;
  const words = ["Synthetic **bold", "Synthetic **bold** words <img src=x onerror=alert(1)>", "Synthetic **bold** words <img src=x onerror=alert(1)> end."];
  page.on("dialog", (d) => { if (d.message().includes("1") && d.type() === "alert") throw new Error("a script ran"); });
  await page.route("**/api/v1/answers/*", async (route) => {
    const sent = await route.fetch();
    const { result: _, ...body } = (await sent.json()) as Record<string, unknown>;
    if (refused) return route.fulfill({ response: sent, json: { ...body, state: "unavailable", error_code: "policy_denied" } });
    const partial = words[Math.min(asked++, words.length - 1)];
    return route.fulfill({ response: sent, json: { ...body, state: "running", attempts: 1, ...(asked % 4 === 0 ? {} : { partial }) } }); // now and then none
  });
  await signIn(page, "employee-a");
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("How to answer").selectOption("text");
  await page.getByLabel("Message").fill("Synthetic: write slowly");
  await page.getByRole("button", { name: "Send" }).click();
  const answer = page.getByRole("article", { name: "Answer" }).last();
  await expect(answer.getByRole("status")).toContainText("Writing");
  await expect(answer.locator("[data-writing]")).toContainText("words <img src=x onerror=alert(1)> end.");
  await expect(answer.locator("[data-writing] strong")).toHaveText("bold");
  expect(await answer.locator("img").count()).toBe(0);
  await expect(answer.getByRole("button", { name: "Stop" })).toBeVisible();
  const before = asked;
  await expect.poll(() => asked).toBeGreaterThan(before + 5); // the page keeps asking, and a gap keeps the words
  // The page follows a growing answer, and stays put for a person who scrolled up.
  const toEnd = () => page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight - window.scrollY);
  words.push(words[2] + "\n\nSynthetic line.".repeat(60));
  await expect.poll(async () => (await answer.textContent())?.split("Synthetic line.").length).toBeGreaterThan(60);
  await expect.poll(toEnd).toBeLessThan(80);
  await page.evaluate(() => window.scrollTo(0, 0));
  words.push(words[3] + "\n\nSynthetic line.".repeat(30));
  await expect.poll(async () => (await answer.textContent())?.split("Synthetic line.").length).toBeGreaterThan(90);
  expect(await page.evaluate(() => window.scrollY)).toBe(0);
  await expect(answer.locator("[data-writing]")).toContainText("end.");
  refused = true;
  await expect(answer).toContainText("no longer available");
  await expect(answer.locator("[data-writing]")).toHaveCount(0);
  await expect(answer).not.toContainText("Synthetic bold");
});

test("work an answer started is followed on request, and one that needs the owner says so", async ({ page }) => {
  await signIn(page, "employee-a");
  await page.route("**/api/v1/answers/*", async (route) => {
    const sent = await route.fetch();
    const body = (await sent.json()) as Record<string, unknown>;
    if (body.state !== "succeeded") return route.fulfill({ response: sent });
    return route.fulfill({ response: sent, json: { ...body, result: {
      intent: "video_task", rejection: null, answer: "Started: generate video.", grounded: true, releases: [], results: [], capabilities: [],
      steps: [{ capability: "generate_video", outcome: "succeeded" }, { capability: "run_workflow", outcome: "APPROVAL_REQUIRED" }],
      started: [{ capability: "generate_video", state: "started", job_id: JOB, review_id: null },
        { capability: "run_workflow", state: "needs_approval", job_id: null, review_id: "apr-synthetic" }] } } });
  });
  let asked = 0;
  await page.route("**/tools/get_job_status", (route) => { asked += 1; return route.fulfill({ json: { job_id: JOB, state: "succeeded" } }); });
  await page.route("**/tools/get_job_result", (route) => route.fulfill({ json: { job_id: JOB, state: "succeeded", result: { artifact_id: `art-${"a".repeat(32)}`, fps: 24 } } }));
  await page.getByRole("link", { name: "Chat" }).click();
  await page.getByRole("button", { name: "New conversation" }).click();
  await page.getByLabel("How to answer").selectOption("text");
  await page.getByLabel("Message").fill("Synthetic: make a video");
  await page.getByRole("button", { name: "Send" }).click();
  const work = page.getByRole("group", { name: "Started work" });
  await expect(work).toContainText("run workflow: waits for the owner's approval (request apr-synthetic). Nothing has started.", { timeout: 30_000 });
  expect(asked).toBe(0); // nothing is fetched until the person asks
  await work.getByRole("button", { name: "Show the result here" }).click();
  await expect(work.getByText("This video cannot be shown here.")).toBeVisible(); // a made-up file
  await expect(work.getByRole("link", { name: "Download it in the managed viewer" })).toBeVisible();
  expect(asked).toBe(1);
  page.once("dialog", (d) => void d.accept());
  await page.getByRole("button", { name: "Delete" }).click();
});

test("the Knowledge screen asks for each list once when it opens and once after a change", async ({ page }) => {
  await signIn(page, "employee-a");
  const lists = ["list_artifacts", "list_documents", "list_collections", "query_knowledge_graph"];
  let calls: string[] = [];
  page.on("request", (r) => {
    const name = r.url().split("/tools/")[1];
    if (name && lists.includes(name)) calls.push(name);
  });
  await page.getByRole("link", { name: "Knowledge" }).click();
  await expect(page.getByRole("heading", { name: "Your files" })).toBeVisible();
  await page.waitForLoadState("networkidle");
  expect([...calls].sort()).toEqual([...lists].sort());
  calls = [];
  const stored = page.waitForResponse((r) => r.url().endsWith("/tools/store_artifact"));
  await page.locator("input[type=file]").first().setInputFiles({ name: "note.txt", mimeType: "text/plain", buffer: Buffer.from("Synthetic note") });
  const id = String((await (await stored).json()).artifact_id);
  const file = page.getByRole("listitem").filter({ hasText: shortId(id) });
  await expect(file).toHaveCount(1);
  await page.waitForLoadState("networkidle");
  expect([...calls].sort()).toEqual([...lists].sort());
  page.once("dialog", (d) => void d.accept());
  await file.getByRole("button", { name: "Delete" }).click();
  await expect(file).toHaveCount(0);
});
