import { defineConfig, devices } from "@playwright/test";

// End-to-end tests run against a REAL running backend that serves the built
// dashboard (AFR_FRONTEND_DIST) and has demo data loaded (scripts/run_demo.py).
// Required env: AFR_E2E_API_KEY (read scope). Optional: AFR_E2E_BASE_URL.
export default defineConfig({
  testDir: "./e2e",
  timeout: 30_000,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.AFR_E2E_BASE_URL ?? "http://127.0.0.1:8000",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"], viewport: { width: 1400, height: 900 } } }],
});
