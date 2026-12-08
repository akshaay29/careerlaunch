// Logs in once, saves the session for the other projects and records the Preferences as they
// are now (the global teardown restores them). No screenshots or traces here.
import fs from "node:fs";

import { expect, test as setup } from "@playwright/test";

import { accessTokenFrom, apiWithToken, uiLogin } from "./support/auth";
import { API_URL, AUTH_DIR, AUTH_FILE, PREFS_BEFORE_FILE } from "./support/paths";

setup("warm up the API", async ({ request }) => {
  setup.setTimeout(180_000);
  // The API may be cold (free tier): wake it before the UI depends on it.
  await expect(async () => {
    const res = await request.get(`${API_URL}/api/v1/public/health`, { timeout: 60_000 });
    expect(res.ok()).toBeTruthy();
  }).toPass({ timeout: 170_000 });
});

setup("log in and record Preferences", async ({ page, context }) => {
  fs.mkdirSync(AUTH_DIR, { recursive: true });
  await uiLogin(page);
  await expect(page).toHaveURL(/\/(dashboard|onboarding)/);

  // The first-run tour would otherwise open over every dashboard visit; tour.spec.ts clears
  // this record itself.
  await page.evaluate(() =>
    window.localStorage.setItem(
      "careerlaunch.tour.v1",
      JSON.stringify({ status: "skipped", at: new Date().toISOString() }),
    ),
  );
  await context.storageState({ path: AUTH_FILE });

  const api = await apiWithToken(accessTokenFrom(await context.cookies()));
  try {
    const res = await api.get("/api/v1/preferences");
    expect(res.ok()).toBeTruthy();
    const prefs = await res.json();
    // Keep the first snapshot of a run series: a re-run of setup after an interrupted run
    // must not overwrite the true "before" with values the suite changed.
    if (!fs.existsSync(PREFS_BEFORE_FILE)) {
      fs.writeFileSync(PREFS_BEFORE_FILE, JSON.stringify(prefs, null, 2));
    }
  } finally {
    await api.dispose();
  }
});
