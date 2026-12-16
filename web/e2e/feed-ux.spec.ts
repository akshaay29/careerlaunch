// spec-feed-ux (v1.0.12): the phone filter sheet, chip counts, "new since your last visit",
// age flags and the job description on the listing page. Read-only: nothing is saved.
import type { Page } from "@playwright/test";

import { expect, test } from "./support/fixtures";

async function feedReady(page: Page) {
  await expect(page.getByTestId("feed").or(page.getByTestId("feed-setup-needed"))).toBeVisible({
    timeout: 45_000,
  });
  test.skip(
    (await page.getByTestId("feed-setup-needed").count()) > 0,
    "Feed asks to finish setup (no ranked feed for this account).",
  );
  // Interactive only once hydrated (the location box is on every screen size).
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="feed-location"]');
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  });
}

test.describe("feed UX", () => {
  test("on a phone the bar is compact and every filter is in an accessible sheet @mobile", async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "Phone layout only.");
    await page.goto("/feed?below=1");
    await feedReady(page);
    const button = page.getByTestId("feed-filters-button");
    await expect(button).toBeVisible();
    await expect(button).toHaveText(/^Filters( \(\d+\))?$/);
    await expect(page.getByTestId("feed-location")).toBeVisible();
    await expect(page.getByTestId("feed-sort")).toBeVisible();
    // The chips live in the sheet, not in the bar.
    await expect(page.getByTestId("feed-type-internship")).toBeHidden();
    // The bar is short: it ends within the first screen.
    const bar = await page.getByTestId("feed-filters").boundingBox();
    const viewport = page.viewportSize();
    expect(bar && viewport && bar.y + bar.height < viewport.height, "filter bar fits the first screen").toBeTruthy();

    // Opens as a labelled modal dialog with focus inside; Esc closes it and focus returns.
    await button.click();
    const sheet = page.getByRole("dialog", { name: "Filters" });
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId("feed-sheet-type-internship")).toBeVisible();
    await expect(sheet.getByTestId("feed-sheet-source-careers")).toHaveText(/^Company sites \(\d+\)$/);
    expect(await sheet.evaluate((el) => el.contains(document.activeElement))).toBe(true);
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await expect(button).toBeFocused();

    // A change is staged, then applied to the URL.
    await button.click();
    const chip = sheet.getByTestId("feed-sheet-type-internship");
    if ((await chip.getAttribute("aria-disabled")) === "true") {
      test.info().annotations.push({ type: "note", description: "No internships: chip disabled in the sheet" });
      await page.keyboard.press("Escape");
      return;
    }
    await chip.click();
    await expect(chip).toHaveAttribute("aria-pressed", "true");
    await expect(page).not.toHaveURL(/type=internship/);
    await sheet.getByTestId("feed-sheet-apply").click();
    await expect(sheet).toBeHidden();
    await expect(page).toHaveURL(/[?&]type=internship/);
    await expect(button).toHaveText(/^Filters \(\d+\)$/);

    // Clear in the sheet resets the staged filters.
    await button.click();
    await sheet.getByTestId("feed-sheet-clear").click();
    await expect(sheet.getByTestId("feed-sheet-type-internship")).toHaveAttribute("aria-pressed", "false");
    await sheet.getByTestId("feed-sheet-apply").click();
    await expect(page).not.toHaveURL(/type=internship/);
  });

  test("chips show counts; the feed reports what is new since the last visit", async ({ page, isMobile }) => {
    test.skip(isMobile, "Desktop bar.");
    const feedResponse = page.waitForResponse(
      (r) => r.url().includes("/api/v1/feed") && r.url().includes("record_visit=true"),
      { timeout: 45_000 },
    );
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    const body = await (await feedResponse).json();
    await feedReady(page);
    expect(body.facets, "facets on the first page").not.toBeNull();
    expect(body.new_since, "a visit was recorded").not.toBeNull();
    await expect(page.getByTestId("feed-type-internship")).toHaveText(`Internship (${body.facets.job_types.internship})`);
    await expect(page.getByTestId("feed-source-linkedin")).toHaveText(`LinkedIn (${body.facets.source_kinds.linkedin})`);
    for (const [group, kind] of [["careers", "ats"], ["boards", "aggregator"], ["linkedin", "linkedin"]] as const) {
      const chip = page.getByTestId(`feed-source-${group}`);
      if (body.facets.source_kinds[kind] === 0) await expect(chip).toHaveAttribute("aria-disabled", "true");
      else await expect(chip).not.toHaveAttribute("aria-disabled", "true");
    }
    test.info().annotations.push({
      type: "note",
      description: `facets: ${JSON.stringify(body.facets)}`,
    });

    const line = page.getByTestId("feed-new-since");
    if (body.facets.new > 0) {
      await expect(line).toContainText(`${body.facets.new} new since your last visit`);
      await page.getByTestId("feed-new-only").click();
      await expect(page).toHaveURL(/[?&]new=1/);
      await expect(page.getByTestId("listing-new").first()).toBeVisible({ timeout: 20_000 });
      const shown = await page.locator('article[data-testid^="listing-"]').count();
      expect(await page.getByTestId("listing-new").count()).toBe(shown);
    } else {
      await expect(line).toHaveCount(0);
    }
  });

  test("cards show their age, and old postings are flagged, not hidden", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off&sort=newest");
    await feedReady(page);
    const articles = page.locator('article[data-testid^="listing-"]');
    await expect(articles.first()).toBeVisible({ timeout: 30_000 });
    const count = await articles.count();
    for (let i = 0; i < Math.min(count, 6); i += 1) {
      await expect(articles.nth(i).getByTestId("listing-age")).toBeVisible();
    }
    const old = await page.getByTestId("listing-old").count();
    test.info().annotations.push({ type: "note", description: `${old} of ${count} cards flagged 30+ days old` });
  });

  test("the listing page shows the description, or says it is not saved yet", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const first = page.locator('article[data-testid^="listing-"]').first();
    await expect(first).toBeVisible({ timeout: 30_000 });
    await first.getByRole("heading").getByRole("link").click();
    await expect(page.getByTestId("listing-detail")).toBeVisible({ timeout: 30_000 });
    const section = page.getByTestId("listing-description");
    await expect(section).toBeVisible();
    const text = section.getByTestId("listing-description-text");
    const missing = section.getByTestId("listing-description-missing");
    await expect(text.or(missing)).toBeVisible();
    if ((await missing.count()) > 0) {
      await expect(missing).toContainText(/Description not saved yet\. Open it on /);
    } else {
      // Rendered as text: no markup from the source becomes elements.
      expect(await text.locator("script, iframe, img, a").count()).toBe(0);
      const toggle = section.getByTestId("description-toggle");
      if ((await toggle.count()) > 0) {
        await expect(toggle).toHaveAttribute("aria-expanded", "false");
        await toggle.click();
        await expect(toggle).toHaveAttribute("aria-expanded", "true");
        await expect(toggle).toHaveText(/Show less/);
      }
    }
    const link = section.getByTestId("full-description-link");
    await expect(link).toHaveText(/^Full description on /);
    await expect(link).toHaveAttribute("href", /^https:\/\//);
    await expect(link).toHaveAttribute("target", "_blank");
  });
});
