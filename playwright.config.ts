import { defineConfig, devices } from "@playwright/test";

const webURL = "http://127.0.0.1:15173";
const apiURL = "http://127.0.0.1:18000";

export default defineConfig({
  testDir: "./tests/e2e",
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  use: { baseURL: webURL, trace: "retain-on-failure" },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"], locale: "en-US" },
    },
  ],
  webServer: [
    {
      command:
        "uv run --locked --directory apps/server python ../../tests/e2e/serve_api.py",
      url: apiURL + "/api/v1/health",
      env: { NEXUS_DOCKER_SOCKET: "", NEXUS_SECURE_COOKIES: "" },
      gracefulShutdown: { signal: "SIGTERM", timeout: 5000 },
      reuseExistingServer: false,
    },
    {
      command: "npm run dev -- --port 15173",
      url: webURL,
      env: { NEXUS_API_TARGET: apiURL },
      reuseExistingServer: false,
    },
  ],
});
