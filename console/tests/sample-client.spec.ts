// AP4 (ADR-0045): the sample application end to end. It is a separate process that knows only its
// client id: a person signs in to it in the browser (Keycloak, authorization code with PKCE), then
// it uses the application API on its own, until the owner revokes it. Synthetic data; the model
// behind the conversation is the harness's stand-in.
import { type ChildProcessWithoutNullStreams, execFileSync, spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import os from "node:os";
import { expect, test } from "@playwright/test";

const identities = JSON.parse(
  readFileSync(`${os.homedir()}/.config/mcp-pel/secrets/dev-identities.json`, "utf8"),
) as { passwords: Record<string, string> };

function run(issuer: string): { child: ChildProcessWithoutNullStreams; output: () => string } {
  let text = "";
  const child = spawn("uv", ["run", "python", "examples/application_client/demo.py", "--issuer", issuer,
    "--print-url", "--revocation"], { cwd: "..", stdio: "pipe" });
  child.stdout.on("data", (d: Buffer) => { text += d.toString(); });
  child.stderr.on("data", (d: Buffer) => { text += d.toString(); });
  return { child, output: () => text };
}

test("the sample application signs a person in, uses the API within its scopes and stops when revoked", async ({ page }) => {
  test.setTimeout(150_000);
  const { issuer } = JSON.parse(readFileSync(".harness/fixture.json", "utf8")) as { issuer: string };
  const { child, output } = run(issuer);
  try {
    await expect.poll(output, { timeout: 30_000 }).toContain("Open: ");
    const address = /Open: (\S+)/.exec(output())?.[1] ?? "";
    const asked = new URL(address).searchParams;
    expect(asked.get("code_challenge_method")).toBe("S256");
    expect(asked.get("client_id")).toBe("pel-app-sample");
    // Someone else's answer (another state) is not taken for the sign-in.
    expect((await page.request.get("http://127.0.0.1:8912/callback?code=stolen&state=wrong")).status()).toBe(404);
    await page.goto(address);
    await page.locator("#username").fill("employee-a");
    await page.locator("#password").fill(identities.passwords["employee-a"] ?? "");
    await page.locator("#kc-login").click();
    await expect(page.getByText("You can close this page")).toBeVisible();

    await expect.poll(output, { timeout: 90_000 }).toContain("Press Enter when done.");
    const said = output();
    expect(said).toContain("Signed in through pel-app-sample");
    expect(said).toMatch(/\d+ tools in \d+ groups: .*Private files/);
    expect(said).toContain("on ollama");
    expect(said).toContain("The conversation holds 4 messages");
    expect(said).toContain("Indexed it as a searchable document: succeeded");
    expect(said).toContain("sent twice with one key, one job");
    expect(said).toContain("State succeeded; result fields: value");
    expect(said).toContain("Another one, canceled: canceled");
    expect(said).toMatch(/\d+ event\(s\); asking again gives 0\./);
    expect(said).toContain("A job finished. Open the workspace to see it.");
    expect(said).toContain("outside this application's scopes: 403 policy_denied");
    expect(said).not.toContain("ALLOWED");

    execFileSync("uv", ["run", "pelctl", "revoke-app", "pel-app-sample"], { cwd: ".." });
    child.stdin.write("\n");
    await expect.poll(output, { timeout: 30_000 }).toContain("Without a session:");
    expect(output()).toContain("The very next request is refused");
    expect(output()).toContain("Signed in: False");
    expect(output()).not.toMatch(/eyJ[A-Za-z0-9_-]{10,}/); // no token is ever printed
    await expect.poll(() => child.exitCode, { timeout: 10_000 }).toBe(0);
  } finally {
    child.kill();
  }
});
