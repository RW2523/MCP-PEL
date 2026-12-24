// Browser tests for the console and the managed viewer (P8), against the real local stack.
// The harness serves the gateway (with the viewer) and the console and seeds synthetic data.
// The browser is the Chromium already cached on this Spark (PEL_BROWSER overrides it), so no
// browser is downloaded.
import os from "node:os";
import { defineConfig } from "@playwright/test";

const browser =
  process.env.PEL_BROWSER ??
  `${os.homedir()}/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux-arm64/chrome-headless-shell`;

export default defineConfig({
  testDir: "tests",
  timeout: 60_000,
  workers: 1,
  reporter: [["list"]],
  use: {
    headless: true,
    // With the Tailscale name on (P2.8), sign-in pages live at a name the Spark does not
    // resolve itself; `make test-browser` passes a mapping for this browser only.
    launchOptions: {
      executablePath: browser,
      // Chromium's own fake camera (a moving test pattern) for the live vision test (E4).
      args: [
        "--use-fake-device-for-media-stream",
        "--use-fake-ui-for-media-stream",
        ...(process.env.BROWSER_HOST_RULES ? [`--host-resolver-rules=${process.env.BROWSER_HOST_RULES}`] : []),
      ],
    },
    trace: "off",
    screenshot: "off",
  },
  webServer: {
    command: "cd .. && uv run python tools/browser_harness.py console/.harness/fixture.json",
    url: "http://127.0.0.1:8766/api/v1/session",
    timeout: 120_000,
    reuseExistingServer: false,
    stdout: "ignore",
    stderr: "pipe",
    // Stop the harness with SIGTERM and let it close the gateway, end its jobs and revoke the
    // HR case grant it issued; a plain kill left them behind for the next run.
    gracefulShutdown: { signal: "SIGTERM", timeout: 20_000 },
  },
});
