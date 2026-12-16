// spec-fresher-polish (v1.0.13): two quick chip clicks both land, the keyword box, "Not
// interested" with Undo and Settings → Hidden jobs → Unhide (each hidden job is recorded before
// the click, shown again by the test, by afterAll if a step failed, and by the global
// teardown), personal dates on a throwaway Application (Tracker and dashboard), and the
// Tracker's back link. Nothing else is saved; no feed visit is recorded (the suite's fixture
// strips `record_visit`).
import type { Page } from "@playwright/test";

import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";
import {
  type Created,
  cleanupApp,
  createThrowaway,
  forgetHiddenJob,
  readHiddenJobs,
  recordHiddenJob,
} from "./support/throwaway";
import { isoDateIn } from "./support/ui";

const API_PREFIX = "/api/v1";

async function feedReady(page: Page) {
  await expect(page.getByTestId("feed").or(page.getByTestId("feed-setup-needed"))).toBeVisible({
    timeout: 45_000,
  });
  test.skip(
    (await page.getByTestId("feed-setup-needed").count()) > 0,
    "Feed asks to finish setup (no ranked feed for this account).",
  );
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="feed-location"]');
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  });
}

/** The first card of the feed (skips the test when there is none): its test id and id. */
async function firstCard(page: Page): Promise<{ testId: string; id: string }> {
  const card = page.locator('article[data-testid^="listing-"]').first();
  await expect(card.or(page.getByTestId("feed-empty"))).toBeVisible({ timeout: 30_000 });
  test.skip((await card.count()) === 0, "No card in the feed.");
  const testId = (await card.getAttribute("data-testid"))!;
  return { testId, id: testId.replace(/^listing-/, "") };
}

test.describe("feed", () => {
  // Jobs a test hid and did not show again (a failed step) are shown again here; the global
  // teardown tries again and checks.
  test.afterAll(async ({ browser }) => {
    const left = readHiddenJobs();
    if (left.length === 0) return;
    const context = await browser.newContext({ storageState: test.info().project.use.storageState });
    const page = await context.newPage();
    await page.goto("/dashboard");
    const api = await apiFor(context);
    try {
      for (const id of left) {
        const res = await api.delete(`${API_PREFIX}/feed/hidden/${id}`);
        expect(res.status(), `unhide ${id}`).toBe(204);
        forgetHiddenJob(id);
      }
    } finally {
      await api.dispose();
      await context.close();
    }
  });

  test("two chip clicks 50 ms apart both land in the URL", async ({ page, isMobile }) => {
    test.skip(isMobile, "The chips are in the desktop bar.");
    await page.goto("/feed?type=internship&src=linkedin&below=1");
    await feedReady(page);
    await expect(page.getByTestId("feed-type-internship")).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("feed-source-linkedin")).toHaveAttribute("aria-pressed", "true");
    // Both clicks in the page, 50 ms apart: faster than the router replaces the URL.
    await page.evaluate(async () => {
      const click = (id: string) =>
        (document.querySelector(`[data-testid="${id}"]`) as HTMLElement | null)?.click();
      click("feed-type-internship");
      await new Promise((resolve) => setTimeout(resolve, 50));
      click("feed-source-linkedin");
    });
    await expect(page).not.toHaveURL(/type=internship/, { timeout: 15_000 });
    await expect(page).not.toHaveURL(/src=linkedin/);
    await expect(page).toHaveURL(/[?&]below=1/);
  });

  test("the keyword box searches the feed and stays in the URL", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const box = page.getByTestId("feed-query");
    await expect(box).toBeVisible();
    await box.fill("engineer");
    await expect(page).toHaveURL(/[?&]q=engineer/, { timeout: 15_000 });
    const cards = page.locator('article[data-testid^="listing-"]');
    await expect(cards.first().or(page.getByTestId("feed-empty"))).toBeVisible({ timeout: 30_000 });
    // The results match: "engineer" (a word prefix) is in each card's title, company or skills.
    await expect(page.getByTestId("feed-refresh-error")).toHaveCount(0);
    const shown = Math.min(await cards.count(), 5);
    for (let i = 0; i < shown; i += 1) {
      await expect(cards.nth(i)).toContainText(/engineer/i);
    }
    // A reload keeps it.
    await page.reload();
    await expect(page.getByTestId("feed-query")).toHaveValue("engineer", { timeout: 30_000 });
  });

  test("Not interested hides a card and Undo brings it back", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const { testId, id } = await firstCard(page);
    recordHiddenJob(id);
    await page.getByTestId(testId).getByTestId("not-interested").click();
    await expect(page.getByTestId(testId)).toBeHidden({ timeout: 20_000 });
    const undo = page.getByTestId("not-interested-undo");
    await expect(undo).toBeVisible();
    await undo.click();
    await expect(page.getByTestId(testId)).toBeVisible({ timeout: 30_000 });
    forgetHiddenJob(id);
  });

  test("a hidden job is listed in Settings and Unhide brings it back", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const { testId, id } = await firstCard(page);
    recordHiddenJob(id);
    await page.getByTestId(testId).getByTestId("not-interested").click();
    await expect(page.getByTestId(testId)).toBeHidden({ timeout: 20_000 });

    await page.goto("/settings/hidden-jobs");
    const row = page.getByTestId(`hidden-job-${id}`);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await row.getByTestId("hidden-job-unhide").click();
    await expect(row).toBeHidden({ timeout: 20_000 });
    await expect(page.getByText("is back in your feed")).toBeVisible();
    forgetHiddenJob(id);

    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await expect(page.getByTestId(testId)).toBeVisible({ timeout: 45_000 });
  });
});

test.describe("tracker", () => {
  test.describe.configure({ mode: "serial" });
  let app: Created | null = null;

  test.afterAll(async ({ browser }) => {
    if (!app) return;
    const context = await browser.newContext({ storageState: test.info().project.use.storageState });
    const page = await context.newPage();
    await page.goto("/dashboard");
    await cleanupApp(page, app.id);
    await context.close();
  });

  test("my own deadline and follow-up date show in Upcoming deadlines", async ({ page }) => {
    app = await createThrowaway(page, "dates");
    await expect(page.getByRole("link", { name: "Back to Tracker" })).toHaveAttribute("href", "/tracker");
    const dates = page.getByTestId(`personal-dates-${app.id}`);
    // Today: first in the dashboard's short list.
    await dates.getByTestId("personal-deadline").fill(isoDateIn(0));
    await dates.getByTestId("follow-up-on").fill(isoDateIn(0));
    await dates.getByTestId("personal-dates-save").click();
    await expect(dates.getByTestId("personal-dates-save")).toBeDisabled({ timeout: 20_000 });

    await page.goto("/tracker?view=list");
    const deadlines = page.getByTestId("upcoming-deadlines");
    await expect(deadlines.getByTestId("deadline-personal").filter({ hasText: app.title })).toBeVisible({
      timeout: 30_000,
    });
    await expect(deadlines.getByTestId("deadline-follow_up").filter({ hasText: app.title })).toContainText(
      "Follow up",
    );
    const row = page.getByTestId(`application-${app.id}`);
    await expect(row.getByTestId("personal-dates-line")).toContainText("Your deadline");

    await page.goto("/dashboard");
    const card = page.getByTestId("dashboard-deadlines");
    await expect(
      card.getByTestId("dashboard-deadline-personal").filter({ hasText: app.title }),
    ).toContainText("Your deadline", { timeout: 30_000 });
    await expect(
      card.getByTestId("dashboard-deadline-follow_up").filter({ hasText: app.title }),
    ).toContainText("Follow up");
  });
});
