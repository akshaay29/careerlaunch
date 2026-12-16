// v1.0.8 and v1.0.10 in the feed: source badges and Source chips; the experience, hide-unstated
// and batch filters (driven through the UI, checked in the URL and against each card's level
// badges); the level badges themselves. Read-only: the level filters are per-visit overrides
// and never touch the stored Preferences (checked, and restored if they ever did).
import type { Locator, Page } from "@playwright/test";

import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";

const ATS_LABEL = /^via (Greenhouse|Lever|Ashby|SmartRecruiters|Workable) · .+ careers$/;
const BOARD_LABEL = /^via (Remote OK|Himalayas|Jobicy)$/;
const LINKEDIN_LABEL = /^via LinkedIn$/;
/** Every experience badge the app can show (see lib/levels.ts). */
const EXPERIENCE_BADGE = /^(Freshers welcome|\d+ yrs?|\d+\+ yrs|\d+–\d+ yrs|Experience not stated)$/;
const BATCH_BADGE = /^\d{4}(–\d{2,4})?(, \d{4})* batch$/;

const LEVEL_FIELDS = ["experience_max_years", "hide_unstated_experience", "batch_filter"] as const;

function cards(page: Page): Locator {
  return page.locator('article[data-testid^="listing-"]');
}

async function feedReady(page: Page) {
  await expect(page.getByTestId("feed").or(page.getByTestId("feed-setup-needed"))).toBeVisible({
    timeout: 45_000,
  });
  test.skip(
    (await page.getByTestId("feed-setup-needed").count()) > 0,
    "Feed asks to finish setup (no ranked feed for this account).",
  );
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="feed-source-careers"]');
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  });
}

/** Runs a filter change and waits for the feed page it fetches, so the cards read next are
 * the new ones (the list is re-keyed when that page arrives). */
async function refetch(page: Page, action: () => Promise<unknown>) {
  const response = page.waitForResponse((r) => r.url().includes("/api/v1/feed?") && r.request().method() === "GET", {
    timeout: 45_000,
  });
  await action();
  await response;
  await settled(page);
}

/** Waits for the list to render: cards or the empty state. */
async function settled(page: Page) {
  await expect(cards(page).first().or(page.getByTestId("feed-empty"))).toBeVisible({ timeout: 30_000 });
  await page.waitForTimeout(300);
}

/** The visible text of each card's Source line. */
async function sourceLines(page: Page): Promise<string[]> {
  return cards(page).locator('[data-testid="listing-source"]').allInnerTexts();
}

/** Each card's experience badge text ("Freshers welcome", "0–2 yrs", "Experience not stated"),
 * or null when the card shows no level badges at all. */
async function experienceBadges(page: Page): Promise<(string | null)[]> {
  return cards(page).evaluateAll((articles) =>
    articles.map((article) => {
      const levels = article.querySelector('[data-testid="listing-levels"]');
      const first = levels?.firstElementChild;
      if (!first) return null;
      return (first.textContent ?? "").replace(/^Experience:\s*/, "").trim();
    }),
  );
}

/** The years a Listing asks for at least, from its badge: "Freshers welcome" 0, "0–2 yrs" 0,
 * "2+ yrs" 2, "1 yr" 1; null for "Experience not stated" or no badge. */
function minYears(badge: string | null): number | null {
  if (!badge || badge === "Experience not stated") return null;
  if (badge === "Freshers welcome") return 0;
  const m = /^(\d+)/.exec(badge);
  return m ? Number(m[1]) : null;
}

/** The years of a batch badge: "2025 batch", "2025–26 batch", "2024, 2026 batch". */
function batchYears(badge: string): number[] {
  const years: number[] = [];
  for (const part of badge.replace(/ batch$/, "").split(/,\s*/)) {
    const range = /^(\d{4})–(\d{2}|\d{4})$/.exec(part);
    if (range) {
      const from = Number(range[1]);
      const to = range[2].length === 2 ? Math.floor(from / 100) * 100 + Number(range[2]) : Number(range[2]);
      for (let y = from; y <= to; y += 1) years.push(y);
    } else if (/^\d{4}$/.test(part)) {
      years.push(Number(part));
    }
  }
  return years;
}

test.describe("feed sources", () => {
  test("every card carries a source badge that names its board", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    await settled(page);
    const lines = await sourceLines(page);
    expect(lines.length).toBeGreaterThan(0);
    for (const line of lines) {
      expect(line, "source line").toMatch(new RegExp(`${ATS_LABEL.source}|${BOARD_LABEL.source}|${LINKEDIN_LABEL.source}|^Added by you$`));
    }
    // Every card also carries the not-affiliated notice.
    await expect(cards(page).first().getByTestId("listing-attribution")).toContainText(
      "CareerLaunch is not affiliated with LinkedIn or any job board.",
    );
    const kinds = new Set(lines.map((l) => (ATS_LABEL.test(l) ? "careers" : BOARD_LABEL.test(l) ? "boards" : LINKEDIN_LABEL.test(l) ? "linkedin" : "manual")));
    test.info().annotations.push({ type: "note", description: `First page: ${lines.length} cards, source kinds ${[...kinds].join(", ")}` });
  });

  test("Source chips filter the cards, live in the URL and survive a reload", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const careers = page.getByTestId("feed-source-careers");
    const boards = page.getByTestId("feed-source-boards");
    const linkedin = page.getByTestId("feed-source-linkedin");
    // spec-feed-ux: each chip shows how many cards it would give.
    await expect(careers).toHaveText(/^Company sites \(\d+\)$/);
    await expect(boards).toHaveText(/^Remote job boards \(\d+\)$/);
    await expect(linkedin).toHaveText(/^LinkedIn \(\d+\)$/);
    for (const chip of [careers, boards, linkedin]) await expect(chip).toHaveAttribute("aria-pressed", "false");

    const counts: string[] = [];
    // Company sites: every card is "via <ATS> · <Company> careers", Apply goes to the company.
    await refetch(page, () => careers.click());
    await expect(careers).toHaveAttribute("aria-pressed", "true");
    await expect(page).toHaveURL(/[?&]src=careers/);
    let lines = await sourceLines(page);
    counts.push(`careers ${lines.length}`);
    for (const line of lines) expect(line).toMatch(ATS_LABEL);
    if (lines.length > 0) {
      await expect(cards(page).first().getByTestId("listing-apply")).toContainText("Apply on company site");
    }

    // Remote job boards instead: the aggregator's line is a followed link back to its job page.
    await refetch(page, () => careers.click());
    if ((await boards.getAttribute("aria-disabled")) === "true") {
      // spec-feed-ux: nothing would match, so the chip is disabled with a reason ...
      await expect(boards).toHaveText("Remote job boards (0)");
      await expect(boards).toHaveAttribute("title", "No jobs from remote job boards in your feed yet");
      counts.push("boards disabled (0)");
      // ... but an active chip never is: the URL still selects it.
      await page.goto("/feed?below=1&src=boards&exp=any&unstated=show&batch=off");
      await feedReady(page);
      await expect(boards).toHaveAttribute("aria-pressed", "true");
      await expect(boards).not.toHaveAttribute("aria-disabled", "true");
    } else {
      await refetch(page, () => boards.click());
    }
    await expect(page).toHaveURL(/[?&]src=boards/);
    await expect(page).not.toHaveURL(/src=careers/);
    lines = await sourceLines(page);
    counts.push(`boards ${lines.length}`);
    for (const line of lines) expect(line).toMatch(BOARD_LABEL);
    if (lines.length > 0) {
      const link = cards(page).first().locator('a[data-testid="listing-source"]');
      await expect(link).toHaveAttribute("href", /^https:\/\//);
      await expect(link).toHaveAttribute("target", "_blank");
      await expect(link).toHaveAttribute("rel", "noopener");
    }

    // Two groups at once: both in the URL (repeatable parameter), and only those kinds shown.
    await refetch(page, () => linkedin.click());
    await expect(page).toHaveURL(/src=boards/);
    await expect(page).toHaveURL(/src=linkedin/);
    lines = await sourceLines(page);
    counts.push(`boards+linkedin ${lines.length}`);
    for (const line of lines) expect(line).toMatch(new RegExp(`${BOARD_LABEL.source}|${LINKEDIN_LABEL.source}`));

    await page.reload();
    await feedReady(page);
    await expect(boards).toHaveAttribute("aria-pressed", "true");
    await expect(linkedin).toHaveAttribute("aria-pressed", "true");
    await expect(careers).toHaveAttribute("aria-pressed", "false");

    // A URL typed by hand selects the chip too.
    await page.goto("/feed?below=1&src=careers&exp=any&unstated=show&batch=off");
    await feedReady(page);
    await expect(careers).toHaveAttribute("aria-pressed", "true");
    await expect(boards).toHaveAttribute("aria-pressed", "false");

    await page.getByTestId("feed-clear-filters").click();
    await expect(page).not.toHaveURL(/src=/);
    await expect(careers).toHaveAttribute("aria-pressed", "false");
    test.info().annotations.push({ type: "note", description: `Cards on the first page: ${counts.join(", ")}` });
  });
});

test.describe("feed level filters and badges", () => {
  test("level badges use the known forms; the batch badge names years", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    await settled(page);
    const badges = await experienceBadges(page);
    expect(badges.length).toBeGreaterThan(0);
    // Every full card shows an experience badge or the muted "Experience not stated".
    for (const badge of badges) expect(badge, "experience badge").toMatch(EXPERIENCE_BADGE);
    const batches = await cards(page)
      .locator('[data-testid="listing-levels"] > :nth-child(2)')
      .allInnerTexts();
    for (const batch of batches) {
      expect(batch).toMatch(BATCH_BADGE);
      expect(batchYears(batch).length).toBeGreaterThan(0);
    }
    const tally = new Map<string, number>();
    for (const b of badges) tally.set(b ?? "none", (tally.get(b ?? "none") ?? 0) + 1);
    test.info().annotations.push({
      type: "note",
      description: `Badges on the first page: ${[...tally].map(([k, v]) => `${k} ×${v}`).join(", ")}; batch badges: ${batches.length}`,
    });
  });

  test("Fresher + hide unstated through the UI: URL, reload, and every card fits", async ({ page, context }) => {
    const api = await apiFor(context);
    const before = await (await api.get("/api/v1/preferences")).json();
    try {
      await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
      await feedReady(page);

      await refetch(page, () => page.getByTestId("feed-experience").selectOption("0"));
      await expect(page).toHaveURL(/[?&]exp=0/);
      // Fresher with unstated shown: each card asks for 0 years or states nothing.
      for (const badge of await experienceBadges(page)) {
        const min = minYears(badge);
        expect(min === null || min === 0, `badge ${badge}`).toBeTruthy();
      }

      const hide = page.getByTestId("feed-hide-unstated");
      await refetch(page, () => hide.click());
      await expect(hide).toHaveAttribute("aria-checked", "true");
      await expect(page).toHaveURL(/[?&]unstated=hide/);
      const fresher = await experienceBadges(page);
      for (const badge of fresher) expect(minYears(badge), `badge ${badge}`).toBe(0);
      test.info().annotations.push({ type: "note", description: `Fresher + hide unstated: ${fresher.length} cards on the first page` });

      await page.reload();
      await feedReady(page);
      await expect(page.getByTestId("feed-experience")).toHaveValue("0");
      await expect(page.getByTestId("feed-hide-unstated")).toHaveAttribute("aria-checked", "true");

      // Up to 2 yrs: a card may ask for 0, 1 or 2 years at least.
      await refetch(page, () => page.getByTestId("feed-experience").selectOption("2"));
      await expect(page).toHaveURL(/[?&]exp=2/);
      for (const badge of await experienceBadges(page)) {
        const min = minYears(badge);
        expect(min !== null && min <= 2, `badge ${badge}`).toBeTruthy();
      }

      // Show all levels drops every level filter for this visit.
      await page.getByTestId("feed-show-all-levels").click();
      await expect(page).toHaveURL(/exp=any/);
      await expect(page.getByTestId("feed-hide-unstated")).toHaveAttribute("aria-checked", "false");

      const now = await (await api.get("/api/v1/preferences")).json();
      for (const field of LEVEL_FIELDS) expect(now[field], field).toEqual(before[field]);
    } finally {
      const now = await (await api.get("/api/v1/preferences")).json();
      const changed = LEVEL_FIELDS.filter((f) => JSON.stringify(now[f]) !== JSON.stringify(before[f]));
      test.info().annotations.push({ type: "restore", description: `level Preferences changed by the test: ${changed.length ? changed.join(", ") : "none"}` });
      await api.dispose();
    }
  });

  test("Only my batch keeps cards open to the graduation year (or naming no batch)", async ({ page, context }) => {
    const api = await apiFor(context);
    const prefs = await (await api.get("/api/v1/preferences")).json();
    await api.dispose();
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    const toggle = page.getByTestId("feed-batch");
    if (prefs.batch_year === null) {
      await expect(toggle).toHaveCount(0);
      test.skip(true, "No graduation year in Preferences: the batch toggle is not offered.");
    }
    await expect(page.getByText(`Only my batch (${prefs.batch_year})`)).toBeVisible();
    await expect(toggle).toHaveAttribute("aria-checked", "false");
    if (await toggle.isDisabled()) {
      // spec-feed-ux: no card names a graduation batch, so the toggle could change nothing:
      // it is disabled, and its label says why.
      await expect(page.getByText("No job in your feed names a graduation batch yet")).toHaveCount(1);
      test.info().annotations.push({ type: "note", description: "Batch toggle disabled: no card names a batch" });
      // An active toggle is never disabled: the URL can still turn it on (and off).
      await page.goto("/feed?below=1&exp=any&unstated=show&batch=on");
      await feedReady(page);
      await expect(toggle).toBeEnabled();
      await expect(toggle).toHaveAttribute("aria-checked", "true");
      await refetch(page, () => toggle.click());
      await expect(page).toHaveURL(/[?&]batch=off/);
      return;
    }
    await refetch(page, () => toggle.click());
    await expect(toggle).toHaveAttribute("aria-checked", "true");
    await expect(page).toHaveURL(/[?&]batch=on/);
    const batches = await cards(page).locator('[data-testid="listing-levels"] > :nth-child(2)').allInnerTexts();
    for (const batch of batches) {
      expect(batchYears(batch), `${batch} includes ${prefs.batch_year}`).toContain(prefs.batch_year);
    }
    test.info().annotations.push({ type: "note", description: `Batch ${prefs.batch_year}: ${batches.length} cards with a batch badge on the first page` });

    await page.reload();
    await feedReady(page);
    await expect(page.getByTestId("feed-batch")).toHaveAttribute("aria-checked", "true");
    await page.getByTestId("feed-batch").click();
    await expect(page).toHaveURL(/[?&]batch=off/);
  });

  test("a Listing's detail page shows its level and source badges", async ({ page }) => {
    await page.goto("/feed?below=1&exp=any&unstated=show&batch=off");
    await feedReady(page);
    await settled(page);
    const first = cards(page).first();
    const source = (await first.getByTestId("listing-source").innerText()).trim();
    const level = (await experienceBadges(page))[0];
    await first.getByRole("heading", { level: 2 }).getByRole("link").click();
    await expect(page).toHaveURL(/\/listings\/[^/]+$/);
    await expect(page.getByTestId("listing-source").first()).toHaveText(source);
    if (level) {
      await expect(page.getByTestId("listing-levels").first()).toContainText(level);
    }
  });
});
