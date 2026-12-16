// spec-feed-ux (v1.0.12): the phone filter sheet, chip counts, "new since your last visit",
// age flags and the job description on the listing page. Nothing is saved, and no feed visit is
// recorded (the suite's fixture strips `record_visit`), except in the one test tagged
// @records-visit, which runs only with E2E_RECORD_VISIT=1: it moves the account's "new since"
// baseline, and putting it back needs SQL.
import type { Page, Response } from "@playwright/test";

import { RECORDS_VISIT_TAG, expect, test } from "./support/fixtures";

type FeedBody = {
  state: string;
  items: Array<{
    id: string;
    source: string;
    posted_at: string | null;
    first_seen_at: string;
  }>;
  new_since: string | null;
  facets: null | {
    new: number | null;
    job_types: Record<string, number>;
    source_kinds: Record<string, number>;
  };
  facets_approximate?: boolean;
};

const isFirstFeedPage = (r: Response) => {
  const url = new URL(r.url());
  return (
    url.pathname.endsWith("/api/v1/feed") &&
    !url.searchParams.has("cursor") &&
    url.searchParams.get("include_facets") !== "true"
  );
};

/** spec-fresher-polish: the counts come in their own request after the cards. */
const isFacetsRequest = (r: Response) => {
  const url = new URL(r.url());
  return url.pathname.endsWith("/api/v1/feed") && url.searchParams.get("include_facets") === "true";
};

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

/** Opens the feed and returns its first page's JSON. */
async function openFeed(page: Page, path: string): Promise<FeedBody> {
  const response = page.waitForResponse(isFirstFeedPage, { timeout: 45_000 });
  await page.goto(path);
  const body = (await (await response).json()) as FeedBody;
  await feedReady(page);
  return body;
}

test.describe("feed UX", () => {
  test("on a phone the bar is compact and every filter is in an accessible sheet @mobile", async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "Phone layout only.");
    await openFeed(page, "/feed?below=1");
    const button = page.getByTestId("feed-filters-button");
    await expect(button).toBeVisible();
    await expect(button).toHaveText(/^Filters( \(\d+\))?$/);
    await expect(page.getByTestId("feed-location")).toBeVisible();
    await expect(page.getByTestId("feed-sort")).toBeVisible();
    // The chips live in the sheet, not in the bar.
    await expect(page.getByTestId("feed-type-internship")).toBeHidden();
    // The bar is short, and the first job starts near the first screen.
    const viewport = page.viewportSize();
    const bar = await page.getByTestId("feed-filters").boundingBox();
    expect(bar && viewport && bar.y + bar.height < viewport.height, "filter bar fits the first screen").toBeTruthy();
    const firstCard = page.locator('article[data-testid^="listing-"]').first();
    if ((await firstCard.count()) > 0) {
      const card = await firstCard.boundingBox();
      expect(
        card && viewport && card.y <= viewport.height * 1.1,
        `first job card starts within 1.1 screens (top ${card?.y}, screen ${viewport?.height})`,
      ).toBeTruthy();
    }

    // Opens as a labelled modal dialog with focus inside; Tab stays inside; Esc closes it and
    // focus returns.
    await button.click();
    const sheet = page.getByRole("dialog", { name: "Filters" });
    await expect(sheet).toBeVisible();
    await expect(sheet.getByTestId("feed-sheet-type-internship")).toBeVisible();
    await expect(sheet.getByTestId("feed-sheet-source-careers")).toHaveText(/^Company sites \(~?\d+\)$/);
    expect(await sheet.evaluate((el) => el.contains(document.activeElement))).toBe(true);
    for (let i = 0; i < 25; i += 1) {
      await page.keyboard.press("Tab");
      expect(await sheet.evaluate((el) => el.contains(document.activeElement)), `Tab ${i + 1} stays in the sheet`).toBe(
        true,
      );
    }
    // Counts are hints in the sheet: nothing is disabled.
    expect(await sheet.locator('[aria-disabled="true"]').count()).toBe(0);
    await page.keyboard.press("Escape");
    await expect(sheet).toBeHidden();
    await expect(button).toBeFocused();

    // The phone's Back closes the sheet and stays on the feed.
    const feedUrl = page.url();
    await button.click();
    await expect(sheet).toBeVisible();
    await page.goBack();
    await expect(sheet).toBeHidden();
    expect(page.url()).toBe(feedUrl);

    // A change is staged, then applied to the URL.
    await button.click();
    const chip = sheet.getByTestId("feed-sheet-type-internship");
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
    const counted = page.waitForResponse(isFacetsRequest, { timeout: 45_000 });
    const first = await openFeed(page, "/feed?below=1&exp=any&unstated=show&batch=off");
    // The cards never wait for the counts: the first page comes without them.
    expect(first.facets, "no counts on the cards' request").toBeNull();
    const body = (await (await counted).json()) as FeedBody;
    expect(body.facets, "counts in their own request").not.toBeNull();
    const facets = body.facets!;
    const approx = body.facets_approximate ? "~" : "";
    await expect(page.getByTestId("feed-type-internship")).toHaveText(`Internship (${approx}${facets.job_types.internship})`);
    await expect(page.getByTestId("feed-source-linkedin")).toHaveText(`LinkedIn (${approx}${facets.source_kinds.linkedin})`);
    for (const [group, kind] of [["careers", "ats"], ["boards", "aggregator"], ["linkedin", "linkedin"]] as const) {
      const chip = page.getByTestId(`feed-source-${group}`);
      if (facets.source_kinds[kind] === 0 && !body.facets_approximate) {
        await expect(chip).toHaveAttribute("aria-disabled", "true");
      } else {
        await expect(chip).not.toHaveAttribute("aria-disabled", "true");
      }
    }
    test.info().annotations.push({ type: "note", description: `facets: ${JSON.stringify(facets)}` });

    const line = page.getByTestId("feed-new-since");
    if ((facets.new ?? 0) > 0) {
      await expect(line).toContainText(`${facets.new} new since your last visit`);
      await page.getByTestId("feed-new-only-banner").click();
      await expect(page).toHaveURL(/[?&]new=1/);
      await expect(page.getByTestId("listing-new").first()).toBeVisible({ timeout: 20_000 });
      const shown = await page.locator('article[data-testid^="listing-"]').count();
      expect(await page.getByTestId("listing-new").count()).toBe(shown);
    } else {
      await expect(line).toHaveCount(0);
    }
  });

  test(`a page load records one visit, refetches none ${RECORDS_VISIT_TAG}`, async ({ page, isMobile }) => {
    test.skip(isMobile, "Desktop bar.");
    test.skip(
      process.env.E2E_RECORD_VISIT !== "1",
      "Moves the account's 'new since' baseline (restoring it needs SQL): set E2E_RECORD_VISIT=1.",
    );
    const visits: string[] = [];
    page.on("request", (r) => {
      const url = new URL(r.url());
      if (url.pathname.endsWith("/api/v1/feed") && url.searchParams.has("record_visit")) visits.push(r.url());
    });
    await openFeed(page, "/feed?below=1&exp=any&unstated=show&batch=off");
    // A filter change and the sort refetch the first page without recording a visit.
    const refetch = page.waitForResponse(isFirstFeedPage);
    await page.getByTestId("feed-sort").selectOption("newest");
    await refetch;
    expect(visits.length, "one visit per page load").toBe(1);
  });

  test("cards show their age, and old postings are flagged, not hidden", async ({ page }) => {
    const body = await openFeed(page, "/feed?below=1&exp=any&unstated=show&batch=off");
    const articles = page.locator('article[data-testid^="listing-"]');
    await expect(articles.first()).toBeVisible({ timeout: 30_000 });
    const count = await articles.count();
    for (let i = 0; i < Math.min(count, 6); i += 1) {
      await expect(articles.nth(i).getByTestId("listing-age-label")).toBeVisible();
    }
    // Clearly old (32+ days, past any time-zone edge) on this page: it must be flagged, with
    // its age label beside the flag.
    const DAY = 86_400_000;
    const clearlyOld = body.items.filter((item) => {
      const at = Date.parse(item.posted_at ?? item.first_seen_at);
      return Date.now() - at > 32 * DAY;
    });
    const old = page.getByTestId("listing-old");
    if (clearlyOld.length > 0) {
      const card = page.getByTestId(`listing-${clearlyOld[0].id}`);
      await expect(card.getByTestId("listing-old")).toBeVisible();
      await expect(card.getByTestId("listing-old")).toContainText(/^(Posted|Seen) 30\+ days ago, may be closed/);
      await expect(card.getByTestId("listing-age-label")).toBeVisible();
    }
    test.info().annotations.push({
      type: "note",
      description: `${await old.count()} of ${count} cards flagged 30+ days old (${clearlyOld.length} clearly old)`,
    });
  });

  test("the listing page shows the description, or says it is not saved yet", async ({ page }) => {
    const body = await openFeed(page, "/feed?below=1&exp=any&unstated=show&batch=off");
    const pick = body.items.find((item) => item.source !== "manual");
    test.skip(!pick, "No job from a source in the feed.");
    const detail = page.waitForResponse(
      (r) => new URL(r.url()).pathname.endsWith(`/api/v1/listings/${pick!.id}`),
      { timeout: 30_000 },
    );
    await page.getByTestId(`listing-${pick!.id}`).getByRole("heading").getByRole("link").click();
    const listing = (await (await detail).json()) as {
      description: string | null;
      description_kind: string | null;
    };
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
      if (listing.description_kind === "excerpt") {
        await expect(section.getByRole("heading", { name: "Description (excerpt)" })).toBeVisible();
        await expect(section.getByTestId("listing-description-note")).toContainText(/^An excerpt only/);
        expect((listing.description ?? "").length).toBeLessThanOrEqual(500);
      } else {
        expect((listing.description ?? "").length).toBeLessThanOrEqual(2500);
      }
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
