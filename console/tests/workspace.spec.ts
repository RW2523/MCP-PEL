// W1 workspace browser tests (ADR-0035), through the real Keycloak sign-in. Synthetic identities
// only. As for the console and viewer, what the page shows is never the control: each test also
// calls the API directly in the wrong way and expects the server to refuse.
import { readFileSync } from "node:fs";
import os from "node:os";
import { type Browser, expect, type Page, test } from "@playwright/test";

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

test("on a phone-sized screen the navigation sits at the bottom", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  await signIn(page, "employee-a");
  const nav = page.getByRole("navigation", { name: "Workspace" });
  const box = await nav.boundingBox();
  expect(box).not.toBeNull();
  expect((box?.y ?? 0) + (box?.height ?? 0)).toBeGreaterThan(800);
  await page.getByRole("link", { name: "Sessions" }).click();
  await expect(page.getByText("this browser")).toBeVisible();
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
  await page.getByLabel("New note").fill("Synthetic note: I like short answers");
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByText("Synthetic note: I like short answers").first()).toBeVisible();
  await expect(page.getByLabel("Use my saved notes as context for text messages")).not.toBeChecked();
  const forged = await page.evaluate(async () => (await fetch("api/v1/memory", {
    method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body: "forged" }) })).status);
  expect(forged).toBe(403); // no CSRF token
  // notes left by other runs may be listed too: delete one, and exactly one goes
  const mine = page.getByRole("listitem").filter({ hasText: "Synthetic note: I like short answers" });
  const before = await mine.count();
  await mine.first().getByRole("button", { name: "Delete" }).click();
  await expect(mine).toHaveCount(before - 1);
});
