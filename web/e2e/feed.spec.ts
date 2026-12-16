// Area 5: the ranked feed.
import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { toast } from "./support/ui";

const PREF_FIELDS = [
  "role_titles",
  "locations",
  "job_types",
  "batch_year",
  "cgpa",
  "degree",
  "degree_other",
  "work_authorisation",
  "threshold",
  "alert_frequency",
  "timezone",
  "experience_max_years",
  "hide_unstated_experience",
  "batch_filter",
];

async function feedReady(page: import("@playwright/test").Page) {
  await expect(page.getByTestId("feed").or(page.getByTestId("feed-setup-needed"))).toBeVisible({
    timeout: 45_000,
  });
  test.skip(
    (await page.getByTestId("feed-setup-needed").count()) > 0,
    "Feed asks to finish setup (no ranked feed for this account).",
  );
  // The filter bar is interactive only once hydrated.
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="feed-type-internship"]');
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  });
}

test.describe("feed", () => {
  // Guard: these specs run on the owner's real account and never press "Refresh now" (it
  // starts paid Apify runs). Any write to the refresh endpoint fails the test before it
  // reaches the server, so a regression is loud.
  test.beforeEach(async ({ page }) => {
    await page.route("**/listings/refresh", async (route) => {
      if (route.request().method() !== "GET") {
        await route.abort();
        throw new Error(`e2e must not start a refresh: ${route.request().method()}`);
      }
      await route.continue();
    });
  });

  test("below-threshold notice, Show them, score badges and Why this score", async ({ page }) => {
    await page.goto("/feed");
    await feedReady(page);
    const notice = page.getByTestId("feed-hidden-notice");
    if ((await notice.count()) === 0) {
      test.info().annotations.push({ type: "note", description: "No Listings below the threshold: notice not shown." });
      await page.goto("/feed?below=1");
    } else {
      await expect(notice).toContainText(/\d+\+? Listings?( matching your filters)? (is|are) below your threshold of \d+\./);
      // The list is re-keyed when the below-threshold page arrives (an open dialog would close
      // with it): click, then wait for that page before opening "Why this score".
      await expect(async () => {
        const refetch = page.waitForResponse(
          (r) => r.url().includes("/api/v1/feed") && r.url().includes("show_below_threshold=true"),
          { timeout: 20_000 },
        );
        await page.getByTestId("feed-show-hidden").click({ timeout: 5_000 });
        await expect(page).toHaveURL(/[?&]below=1/, { timeout: 5_000 });
        await refetch;
      }).toPass({ timeout: 60_000 });
      await page.waitForTimeout(500);
      await expect(notice).toBeHidden();
      await expect(page.getByTestId("feed-below-toggle")).toHaveAttribute("aria-checked", "true");
    }
    const cards = page.locator('[data-testid^="listing-"]').filter({ has: page.getByTestId("match-score") });
    await expect(cards.first()).toBeVisible();
    const first = cards.first();
    await expect(first.getByTestId("match-score")).toContainText(/\d+ \/ 100/);
    await first.getByTestId("why-score").click();
    const dialog = page.getByRole("dialog", { name: "Why this score" });
    await expect(dialog).toBeVisible();
    await expect(dialog.getByTestId("score-breakdown")).toBeVisible();
    await dialog.getByRole("button", { name: "Close" }).click();
    await expect(dialog).toBeHidden();

    // Toggling it off again brings the notice back.
    await page.getByTestId("feed-below-toggle").click();
    await expect(page).not.toHaveURL(/below=1/);
  });

  test("threshold slider saves, persists after reload, and is restored", async ({ page, context }) => {
    await page.goto("/feed");
    await feedReady(page);
    const api = await apiFor(context);
    const before = await (await api.get("/api/v1/preferences")).json();
    try {
      const shown = page.getByTestId("feed-threshold");
      const start = Number(await shown.innerText());
      expect(start).toBe(before.threshold);
      const thumb = page.getByRole("slider");
      await thumb.focus();
      await page.keyboard.press(start >= 50 ? "ArrowLeft" : "ArrowRight");
      await expect(shown).not.toHaveText(String(start));
      const changed = Number(await shown.innerText());
      const saved = toast(page, `Threshold set to ${changed}.`);
      await expect(saved).toBeVisible({ timeout: 20_000 });
      // The toast can be dismissed.
      await saved.getByRole("button", { name: "Dismiss" }).click();
      await expect(saved).toBeHidden();

      await page.reload();
      await feedReady(page);
      await expect(page.getByTestId("feed-threshold")).toHaveText(String(changed));
      const now = await (await api.get("/api/v1/preferences")).json();
      expect(now.threshold).toBe(changed);
    } finally {
      const body = Object.fromEntries(PREF_FIELDS.map((k) => [k, before[k]]));
      const res = await api.put("/api/v1/preferences", { data: body });
      const after = await (await api.get("/api/v1/preferences")).json();
      test.info().annotations.push({
        type: "restore",
        description: `threshold ${before.threshold} -> restored to ${after.threshold} (PUT ${res.status()})`,
      });
      await api.dispose();
      expect(after.threshold).toBe(before.threshold);
    }
  });

  test("filters and sort live in the URL and survive a reload; Clear filters", async ({ page }) => {
    await page.goto("/feed?below=1");
    await feedReady(page);
    const internship = page.getByTestId("feed-type-internship");
    await internship.click();
    await expect(internship).toHaveAttribute("aria-pressed", "true");
    await expect(page).toHaveURL(/type=internship/);

    await page.getByTestId("feed-remote").click();
    await expect(page).toHaveURL(/remote=1/);
    await expect(page.getByTestId("feed-remote")).toHaveAttribute("aria-checked", "true");

    await page.getByTestId("feed-location").fill("Bengaluru");
    // Debounced: the URL follows after the typing stops.
    await expect(page).toHaveURL(/loc=Bengaluru/, { timeout: 5_000 });

    await page.getByTestId("feed-sort").selectOption("newest");
    await expect(page).toHaveURL(/sort=newest/);

    await page.reload();
    await feedReady(page);
    await expect(page.getByTestId("feed-type-internship")).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByTestId("feed-remote")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("feed-location")).toHaveValue("Bengaluru");
    await expect(page.getByTestId("feed-sort")).toHaveValue("newest");
    // Results (or the filtered empty state) render for these filters.
    await expect(
      page.locator('[data-testid^="listing-"]').first().or(page.getByTestId("feed-empty")),
    ).toBeVisible();

    await page.getByTestId("feed-clear-filters").click();
    await expect(page).not.toHaveURL(/type=|remote=|loc=|sort=/);
    await expect(page.getByTestId("feed-type-internship")).toHaveAttribute("aria-pressed", "false");
    await expect(page.getByTestId("feed-location")).toHaveValue("");
    await expect(page.getByTestId("feed-clear-filters")).toHaveCount(0);
  });

  test("experience, unstated and batch live in the URL, survive a reload, never touch Preferences", async ({
    page,
    context,
  }) => {
    const api = await apiFor(context);
    const before = await (await api.get("/api/v1/preferences")).json();
    try {
      await page.goto("/feed?below=1&exp=0&unstated=hide");
      await feedReady(page);
      await expect(page.getByTestId("feed-experience")).toHaveValue("0");
      await expect(page.getByTestId("feed-hide-unstated")).toHaveAttribute("aria-checked", "true");

      await page.getByTestId("feed-experience").selectOption("2");
      await expect(page).toHaveURL(/exp=2/);
      await page.getByTestId("feed-hide-unstated").click();
      await expect(page).toHaveURL(/unstated=show/);
      const batch = page.getByTestId("feed-batch");
      // spec-feed-ux: a toggle that could change nothing is disabled.
      const hasBatch = (await batch.count()) > 0 && (await batch.isEnabled());
      if (hasBatch) {
        await batch.click();
        await expect(page).toHaveURL(/batch=(on|off)/);
      }

      await page.reload();
      await feedReady(page);
      await expect(page.getByTestId("feed-experience")).toHaveValue("2");
      await expect(page.getByTestId("feed-hide-unstated")).toHaveAttribute("aria-checked", "false");

      // "Show all levels" sets every level filter off for the session.
      await page.getByTestId("feed-show-all-levels").click();
      await expect(page).toHaveURL(/exp=any/);
      await expect(page).toHaveURL(/unstated=show/);
      await expect(page).toHaveURL(/batch=off/);
      await expect(page.getByTestId("feed-experience")).toHaveValue("any");
      await expect(page.getByTestId("feed-show-all-levels")).toHaveCount(0);

      // Overrides are per session: the stored Preferences are unchanged.
      const now = await (await api.get("/api/v1/preferences")).json();
      for (const field of ["experience_max_years", "hide_unstated_experience", "batch_filter"]) {
        expect(now[field]).toBe(before[field]);
      }
    } finally {
      const body = Object.fromEntries(PREF_FIELDS.map((k) => [k, before[k]]));
      const res = await api.put("/api/v1/preferences", { data: body });
      test.info().annotations.push({ type: "restore", description: `Preferences PUT ${res.status()}` });
      await api.dispose();
    }
  });

  test("an empty feed names its filters and offers the ways out (URL only)", async ({ page }) => {
    // A location no Listing has empties the feed; Fresher is a level override.
    await page.goto("/feed?loc=Zzqxville&exp=0");
    await feedReady(page);
    const empty = page.getByTestId("feed-empty");
    await expect(empty).toBeVisible({ timeout: 30_000 });
    await expect(empty).toContainText(/No jobs match .*Zzqxville.*Fresher/);
    const threshold = Number(await page.getByTestId("feed-threshold").textContent());
    if (threshold > 0) await expect(empty).toContainText(`at your threshold of ${threshold}.`);
    // Nothing at all matches this location, so nothing is hidden below the threshold either:
    // no threshold buttons, and no separate hidden-Listings notice beside the empty state.
    await expect(page.getByTestId("feed-empty-lower-threshold")).toHaveCount(0);
    await expect(page.getByTestId("feed-hidden-notice")).toHaveCount(0);
    await expect(page.getByTestId("feed-empty-clear-filters")).toBeVisible();
    await page.getByTestId("feed-empty-show-all-levels").click();
    await expect(page).toHaveURL(/exp=any/);
    await expect(page).toHaveURL(/loc=Zzqxville/);
  });

  test("Load more appends the next page", async ({ page }) => {
    await page.goto("/feed?below=1");
    await feedReady(page);
    const cards = page.locator('[data-testid^="listing-"]').filter({ has: page.getByTestId("match-score") });
    await expect(cards.first()).toBeVisible();
    const more = page.getByRole("button", { name: "Load more" });
    test.skip((await more.count()) === 0, "Only one page of Listings: no Load more.");
    const before = await cards.count();
    await more.click();
    await expect.poll(() => cards.count(), { timeout: 30_000 }).toBeGreaterThan(before);
  });

  test("Apify banner links to Connect Apify and can be dismissed", async ({ page }) => {
    await page.goto("/feed");
    await feedReady(page);
    const banner = page.getByTestId("feed-apify-banner");
    // Shown only without a key (and not yet dismissed in this tab).
    await page.waitForTimeout(1500);
    test.skip((await banner.count()) === 0, "Apify key present: no banner.");
    await expect(page.getByTestId("feed-apify-connect")).toHaveAttribute("href", "/settings/provider-key");
    await banner.getByRole("button", { name: "Dismiss" }).click();
    await expect(banner).toBeHidden();
    await page.reload();
    await feedReady(page);
    await page.waitForTimeout(1500);
    await expect(banner).toHaveCount(0);
  });

  test("Refresh now is present with its state (never clicked)", async ({ page }) => {
    await page.goto("/feed");
    await feedReady(page);
    const button = page.getByTestId("feed-refresh-now");
    await expect(button).toBeVisible();
    const status = page.getByTestId("feed-refresh-status");
    // The button is also disabled while the first status read is in flight (status null), with
    // an empty status line: wait until it is enabled or says why it is not.
    await expect.poll(async () => !(await button.isDisabled()) || (await status.innerText()).trim() !== "", {
      timeout: 30_000,
    }).toBeTruthy();
    if (await button.isDisabled()) {
      await expect(status).not.toBeEmpty();
      const reason = await status.innerText();
      const action = page.getByTestId("feed-refresh-action");
      const href = (await action.count()) ? await action.getAttribute("href") : null;
      test.info().annotations.push({ type: "note", description: `Refresh now disabled: "${reason}" (link: ${href ?? "none"})` });
      if (href) expect(href).toMatch(/^\/(settings|feed)/);
    } else {
      test.info().annotations.push({ type: "note", description: "Refresh now is ENABLED: not clicked (would start an Apify run)." });
    }
  });

  // spec-refresh-incremental: before the click, the button says what it would start and the most
  // it could cost. Read-only: the status is only read, and the button is never clicked.
  test("Refresh now says what it would start and what it could cost (never clicked)", async ({
    page,
    context,
  }) => {
    const api = await apiFor(context);
    const res = await api.get("/api/v1/listings/refresh");
    expect(res.status()).toBe(200);
    const body = (await res.json()) as {
      can_refresh: boolean;
      sources: { source: string }[];
      plan: { sources: { source: string; label: string; will_run: boolean; usd: number }[]; total_usd: number };
    };
    expect(body.plan.sources.length).toBeGreaterThan(0);
    expect(body.plan.sources[0].source).toBe("linkedin"); // the order: LinkedIn first

    await page.goto("/feed");
    await feedReady(page);
    const button = page.getByTestId("feed-refresh-now");
    await expect(button).toBeVisible();
    const starts = body.plan.sources.filter((s) => s.will_run);
    const plan = page.getByTestId("feed-refresh-plan");
    if (body.can_refresh && starts.length > 0) {
      await expect(plan).toBeVisible({ timeout: 30_000 });
      await expect(plan).toContainText(/^Starts /);
      for (const source of starts) await expect(plan).toContainText(source.label);
    } else {
      // Nothing would start: the button says why (disabled, with a reason) and shows no plan.
      await expect.poll(async () => await button.isDisabled(), { timeout: 30_000 }).toBeTruthy();
      await expect(page.getByTestId("feed-refresh-status")).not.toBeEmpty();
      await expect(plan).toHaveCount(0);
    }
  });
});
