import { defineConfig, devices } from "@playwright/test";

// UI smoke test: real Next.js + real FastAPI, with a scripted fake Claude (backend/tests/e2e_server.py).
// Run: npm run e2e   (needs backend/.venv; does not touch your dev servers on :3000 / :8100)
export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: "http://localhost:3001", trace: "retain-on-failure", screenshot: "only-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `"${process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python"}" -m tests.e2e_server 8101`,
      cwd: "../backend",
      url: "http://127.0.0.1:8101/api/openapi.json",
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: "npx next dev -p 3001",
      env: { API_INTERNAL_URL: "http://127.0.0.1:8101", NEXT_DIST_DIR: ".next-e2e" },
      url: "http://localhost:3001/login",
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
