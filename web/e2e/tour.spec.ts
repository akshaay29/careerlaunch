// Area 4: the first-run dashboard tour (localStorage only).
import type { Page } from "@playwright/test";

import { expect, test } from "./support/fixtures";
import { expectCardsSettled, openAccountMenu } from "./support/ui";

const KEY = "careerlaunch.tour.v1";

/** Opens the dashboard as a browser that has never seen the tour. */
async function freshDashboard(page: Page) {
  await page.goto("/dashboard");
  await page.evaluate((key) => window.localStorage.removeItem(key), KEY);
  await page.reload();
  await expectCardsSettled(page);
}

async function tourRecord(page: Page): Promise<{ status?: string } | null> {
  return page.evaluate((key) => {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as { status?: string }) : null;
  }, KEY);
}

test.describe("first-run tour", () => {
  test("starts by itself; Next, Back, step counter and Done", async ({ page }) => {
    await freshDashboard(page);
    const tour = page.getByTestId("dashboard-tour");
    await expect(tour).toBeVisible({ timeout: 15_000 });
    // The visible counter (the live region also holds a screen-reader copy).
    const count = page.locator('[data-testid="dashboard-tour-count"] > [aria-hidden="true"]');
    await expect(count).toContainText(/^Step 1 of \d$/);
    const total = Number(/of (\d)/.exec(await count.innerText())![1]);
    expect(total).toBeGreaterThanOrEqual(4);
    const firstTitle = await tour.getByRole("heading").innerText();

    await page.getByTestId("dashboard-tour-next").click();
    await expect(count).toContainText(`Step 2 of ${total}`);
    await expect(tour.getByRole("heading")).not.toHaveText(firstTitle);
    await expect(page.locator("[data-tour-active]")).toHaveCount(1);

    await tour.getByRole("button", { name: "Back" }).click();
    await expect(count).toContainText(`Step 1 of ${total}`);
    await expect(tour.getByRole("heading")).toHaveText(firstTitle);

    for (let step = 2; step <= total; step++) {
      await page.getByTestId("dashboard-tour-next").click();
      await expect(count).toContainText(`Step ${step} of ${total}`);
    }
    await expect(page.getByTestId("dashboard-tour-next")).toHaveText(/Done/);
    await page.getByTestId("dashboard-tour-next").click();
    await expect(tour).toBeHidden();
    expect((await tourRecord(page))?.status).toBe("completed");

    // It does not start again.
    await page.reload();
    await expectCardsSettled(page);
    await page.waitForTimeout(1500);
    await expect(tour).toBeHidden();
  });

  test("Skip tour closes it and remembers", async ({ page }) => {
    await freshDashboard(page);
    await expect(page.getByTestId("dashboard-tour")).toBeVisible({ timeout: 15_000 });
    await page.getByTestId("dashboard-tour-skip").click();
    await expect(page.getByTestId("dashboard-tour")).toBeHidden();
    expect((await tourRecord(page))?.status).toBe("skipped");
  });

  test("Escape closes it", async ({ page }) => {
    await freshDashboard(page);
    await expect(page.getByTestId("dashboard-tour")).toBeVisible({ timeout: 15_000 });
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("dashboard-tour")).toBeHidden();
    expect((await tourRecord(page))?.status).toBe("skipped");
  });

  test("Take the tour from the account menu replays it @mobile", async ({ page, isMobile }) => {
    await page.goto("/dashboard");
    await expectCardsSettled(page);
    await expect(page.getByTestId("dashboard-tour")).toBeHidden();
    const menu = await openAccountMenu(page, isMobile);
    await menu.getByRole("menuitem", { name: "Take the tour" }).click();
    await expect(page.getByTestId("dashboard-tour")).toBeVisible({ timeout: 15_000 });
    await expect(page.locator('[data-testid="dashboard-tour-count"] > [aria-hidden="true"]')).toHaveText(/^Step 1 of/);
    await page.getByTestId("dashboard-tour-skip").click();
    await expect(page.getByTestId("dashboard-tour")).toBeHidden();
  });

  test("Take the tour from another page opens the dashboard and replays it", async ({ page, isMobile }) => {
    await page.goto("/settings");
    const menu = await openAccountMenu(page, isMobile);
    await menu.getByRole("menuitem", { name: "Take the tour" }).click();
    await expect(page).toHaveURL(/\/dashboard/);
    await expect(page.getByTestId("dashboard-tour")).toBeVisible({ timeout: 20_000 });
    // The ?tour=1 replay parameter is removed once used.
    await expect(page).toHaveURL(/\/dashboard$/);
    await page.keyboard.press("Escape");
  });

  test("on a phone a step whose anchor is scrolled away becomes a bottom sheet @mobile", async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "Bottom sheet is checked on the mobile project.");
    // A short phone screen, so the dashboard is long enough to scroll the anchor away.
    await page.setViewportSize({ width: page.viewportSize()!.width, height: 560 });
    await page.goto("/dashboard?tour=1");
    await expectCardsSettled(page);
    const tour = page.getByTestId("dashboard-tour");
    await expect(tour).toBeVisible({ timeout: 15_000 });
    const viewport = page.viewportSize()!;
    // Anchored at first, inside the screen width.
    let box = (await tour.boundingBox())!;
    expect(box.x).toBeGreaterThanOrEqual(0);
    expect(box.x + box.width).toBeLessThanOrEqual(viewport.width + 1);

    // Scroll the first (in-page) anchor out of view.
    const scrollable = await page.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    test.skip(scrollable < 400, `Dashboard too short to scroll the anchor away (${scrollable}px).`);
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    const anchorBottom = await page.evaluate(
      () => document.querySelector("[data-tour-active]")?.getBoundingClientRect().bottom ?? -1,
    );
    test.skip(anchorBottom > 0, `The step's anchor is still on screen after scrolling (bottom ${anchorBottom}px).`);
    await expect(tour).toHaveAttribute("data-placement", "sheet");
    await page.waitForTimeout(400); // the popover follows on the next frame
    box = (await tour.boundingBox())!;
    expect(box.y + box.height).toBeGreaterThan(viewport.height * 0.6);
    expect(box.y + box.height).toBeLessThanOrEqual(viewport.height + 1);
    expect(box.width).toBeLessThanOrEqual(viewport.width);
    await page.getByTestId("dashboard-tour-skip").click();
    await expect(tour).toBeHidden();
  });
});
