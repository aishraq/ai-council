import { defineConfig } from "@playwright/test";

// Browser tests against a throwaway server running the fake CLIs (see e2e/start-server.sh).
// Uses the installed Google Chrome, so no browser download is needed. Run with `./council e2e`.
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:8799",
    channel: "chrome",
    headless: true,
    viewport: { width: 1280, height: 860 },
  },
  webServer: {
    command: "./e2e/start-server.sh",
    url: "http://127.0.0.1:8799/api/folders",
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
