// End-to-end browser tests against a deployed CareerLaunch (the live site by default).
// Credentials come from the environment (E2E_EMAIL / E2E_PASSWORD) or from a local secrets
// file outside the repo (see e2e/support/env.ts); they are never written to the repo.
import { defineConfig, devices } from "@playwright/test";

import { AUTH_FILE } from "./e2e/support/paths";

const baseURL = process.env.E2E_BASE_URL || "https://getcareerlaunch.vercel.app";

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  // One worker: the suite shares one real account (and its Preferences and Tracker).
  workers: 1,
  fullyParallel: false,
  retries: 1,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [
    ["list"],
    ["html", { outputFolder: "playwright-report", open: "never" }],
    ["json", { outputFile: "test-results/results.json" }],
  ],
  globalTeardown: "./e2e/global-teardown.ts",
  use: {
    baseURL,
    // Failure screenshots are taken by the suite's fixture, with the email and login fields
    // masked (see e2e/support/fixtures.ts).
    screenshot: "off",
    trace: "off",
    video: "off",
    actionTimeout: 20_000,
    navigationTimeout: 45_000,
  },
  projects: [
    {
      // Logs in once and saves the session (no screenshots or traces of the login form).
      name: "setup",
      testMatch: /auth\.setup\.ts/,
      use: { ...devices["Desktop Chrome"], screenshot: "off", trace: "off" },
    },
    {
      name: "chromium",
      testMatch: /.*\.spec\.ts/,
      dependencies: ["setup"],
      use: { ...devices["Desktop Chrome"], storageState: AUTH_FILE },
    },
    {
      // A subset: landing, dashboard, tracker board touch/menu, tour bottom sheet.
      name: "mobile",
      testMatch: /.*\.spec\.ts/,
      grep: /@mobile/,
      dependencies: ["setup"],
      use: { ...devices["Pixel 7"], storageState: AUTH_FILE },
    },
  ],
});
