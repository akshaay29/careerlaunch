// Area 3: the dashboard cards.
import { expect, test } from "./support/fixtures";
import { expectCardsSettled } from "./support/ui";

const STATUSES = ["saved", "applied", "interview", "offer", "rejected", "withdrawn"] as const;

test.describe("dashboard", () => {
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

  test("cards render and none stays loading or errored @mobile", async ({ page }) => {
    await page.goto("/dashboard");
    await expect(page).toHaveURL(/\/dashboard/);
    await expect(page.getByRole("heading", { level: 1, name: /^Good (morning|afternoon|evening)$|^Welcome back$/ })).toBeVisible();
    await expectCardsSettled(page);
    for (const id of ["dashboard-matches", "dashboard-refresh", "dashboard-tracker", "dashboard-deadlines"]) {
      await expect(page.getByTestId(id)).toBeVisible();
    }
    // The setup checklist is shown only while something is left to do.
    const setup = page.getByTestId("dashboard-setup");
    if (await setup.count()) {
      await expect(setup.getByRole("progressbar")).toBeVisible();
      await expect(setup.getByRole("listitem").first()).toBeVisible();
    } else {
      test.info().annotations.push({ type: "note", description: "Setup checklist hidden (setup complete)." });
    }
    await expect(page.locator('[data-testid="dashboard"] [data-card-problem]')).toHaveCount(0);
  });

  test("top matches list or explain why there are none", async ({ page }) => {
    await page.goto("/dashboard");
    await expectCardsSettled(page);
    const card = page.getByTestId("dashboard-matches");
    const empty = card.getByTestId("dashboard-matches-empty");
    if (await empty.count()) {
      await expect(empty).toContainText(/threshold|Preferences|skills/);
      test.info().annotations.push({ type: "note", description: `Top matches empty: ${await empty.innerText()}` });
    } else {
      await expect(card.getByTestId("match-score").first()).toBeVisible();
    }
    await expect(card.getByTestId("dashboard-open-feed")).toHaveAttribute("href", "/feed");
  });

  test("Fresh jobs card shows Refresh now with its state", async ({ page }) => {
    await page.goto("/dashboard");
    await expectCardsSettled(page);
    const card = page.getByTestId("dashboard-refresh");
    const button = card.getByTestId("feed-refresh-now");
    await expect(button).toBeVisible();
    await expect(card.getByTestId("dashboard-refresh-lines")).toContainText("Last run");
    if (await button.isDisabled()) {
      await expect(card.getByTestId("feed-refresh-status")).not.toBeEmpty();
    }
    // Never clicked: a click would start a paid Apify run.
  });

  test("Tracker summary counts link to their board column", async ({ page }) => {
    await page.goto("/dashboard");
    await expectCardsSettled(page);
    const card = page.getByTestId("dashboard-tracker");
    await expect(card.getByTestId("dashboard-applied-week")).toBeVisible();
    for (const status of STATUSES) {
      const link = card.getByTestId(`dashboard-count-${status}`);
      await expect(link).toHaveAttribute("href", `/tracker?view=board&column=${status}`);
      await expect(link).toContainText(/\d+/);
    }
    await card.getByTestId("dashboard-count-applied").click();
    await expect(page).toHaveURL(/\/tracker\?view=board&column=applied$/);
    await expect(page.getByTestId("tracker-board")).toBeVisible();
    await expect(page.locator("#board-column-applied")).toBeFocused();
  });

  test("Upcoming deadlines shows its list or the empty message", async ({ page }) => {
    await page.goto("/dashboard");
    await expectCardsSettled(page);
    const card = page.getByTestId("dashboard-deadlines");
    const empty = card.getByTestId("dashboard-deadlines-empty");
    if (await empty.count()) {
      await expect(empty).toHaveText("No deadlines in the next 30 days.");
    } else {
      const first = card.getByRole("listitem").first();
      await expect(first.getByRole("link")).toHaveAttribute("href", /^\/tracker\/.+/);
    }
  });
});
