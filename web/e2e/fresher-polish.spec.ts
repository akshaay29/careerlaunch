// spec-fresher-polish (v1.0.13): two quick chip clicks both land, the keyword box, "Not
// interested" with Undo (restored at once, and again in afterAll if a step failed), personal
// dates on a throwaway Application, and the Tracker's back link. Nothing else is saved; no
// feed visit is recorded (the suite's fixture strips `record_visit`).
import type { Page } from "@playwright/test";

import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { type Created, cleanupApp, createThrowaway } from "./support/throwaway";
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

test.describe("feed", () => {
  // A job hidden by a test whose Undo did not run is shown again here.
  let hidden: string | null = null;
  test.afterAll(async ({ browser }) => {
    if (!hidden) return;
    const context = await browser.newContext({ storageState: test.info().project.use.storageState });
    const page = await context.newPage();
    await page.goto("/dashboard");
    const api = await apiFor(context);
    try {
      await api.delete(`${API_PREFIX}/feed/hidden/${hidden}`);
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
    await expect(
      page.locator('article[data-testid^="listing-"]').first().or(page.getByTestId("feed-empty")),
    ).toBeVisible({ timeout: 30_000 });
    // A reload keeps it.
    await page.reload();
    await expect(page.getByTestId("feed-query")).toHaveValue("engineer", { timeout: 30_000 });
  });

  test("Not interested hides a card and Undo brings it back", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const card = page.locator('article[data-testid^="listing-"]').first();
    test.skip((await card.count()) === 0, "No card in the feed.");
    const testId = (await card.getAttribute("data-testid"))!;
    const id = testId.replace(/^listing-/, "");
    hidden = id;
    await card.getByTestId("not-interested").click();
    await expect(page.getByTestId(testId)).toBeHidden({ timeout: 20_000 });
    const undo = page.getByTestId("not-interested-undo");
    await expect(undo).toBeVisible();
    await undo.click();
    await expect(page.getByTestId(testId)).toBeVisible({ timeout: 30_000 });
    hidden = null;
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
    await dates.getByTestId("personal-deadline").fill(isoDateIn(5));
    await dates.getByTestId("follow-up-on").fill(isoDateIn(2));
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
  });
});
