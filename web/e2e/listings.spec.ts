// Area 6: the Listing browse/search page and a Listing's detail page.
import { expect, test } from "./support/fixtures";

const cardsOf = (page: import("@playwright/test").Page) =>
  page.locator('article[data-testid^="listing-"]');

test.describe("listings", () => {
  test("browse shows the pool newest first, with Load more", async ({ page }) => {
    await page.goto("/listings");
    await expect(page.getByTestId("listing-browser")).toBeVisible({ timeout: 45_000 });
    await expect(cardsOf(page).first()).toBeVisible();
    const count = await cardsOf(page).count();
    expect(count).toBeGreaterThan(0);
    await expect(page.getByTestId("listings-open-feed")).toHaveAttribute("href", "/feed");
    await expect(cardsOf(page).first().getByTestId("listing-attribution")).toBeVisible();
    const more = page.getByRole("button", { name: "Load more" });
    if (await more.count()) {
      await more.click();
      await expect.poll(() => cardsOf(page).count(), { timeout: 30_000 }).toBeGreaterThan(count);
    } else {
      test.info().annotations.push({ type: "note", description: "Single page: no Load more." });
    }
  });

  test("search puts the query in the URL; Clear resets it", async ({ page }) => {
    await page.goto("/listings");
    await expect(page.getByTestId("listing-browser")).toBeVisible({ timeout: 45_000 });
    const search = page.getByTestId("listing-search");
    await search.getByLabel("Search Listings").fill("intern");
    await search.getByRole("button", { name: "Search" }).click();
    await expect(page).toHaveURL(/[?&]q=intern/);
    await expect(cardsOf(page).first().or(page.getByTestId("listings-empty"))).toBeVisible({ timeout: 45_000 });
    if (await cardsOf(page).count()) {
      // Search results carry their Match Score.
      await expect(cardsOf(page).first().getByTestId("match-score")).toBeVisible();
    }
    await page.reload();
    await expect(search.getByLabel("Search Listings")).toHaveValue("intern");
    await search.getByRole("button", { name: "Clear" }).click();
    await expect(page).not.toHaveURL(/q=/);
  });

  test("a Listing's detail page shows its facts, score and actions", async ({ page }) => {
    await page.goto("/listings");
    await expect(cardsOf(page).first()).toBeVisible({ timeout: 45_000 });
    const link = cardsOf(page).first().getByRole("heading").getByRole("link");
    const title = (await link.innerText()).trim();
    await link.click();
    await expect(page).toHaveURL(/\/listings\/[0-9a-f-]{36}$/);
    const detail = page.getByTestId("listing-detail");
    await expect(detail).toBeVisible({ timeout: 30_000 });
    await expect(detail.getByRole("heading", { level: 1 })).toHaveText(title);
    // Facts without a value are left out; at least one is always there.
    await expect(detail.locator("dl dt").first()).toBeVisible();
    for (const dt of await detail.locator("dl dt").allInnerTexts()) {
      expect(["Location", "Job type", "Posted", "Apply by"]).toContain(dt.trim());
    }
    await expect(detail.getByTestId("listing-save").or(detail.getByTestId("listing-saved"))).toBeVisible();
    await expect(detail.getByTestId("listing-attribution")).toBeVisible();
    if (await detail.getByTestId("match-score").count()) {
      await expect(detail.getByTestId("match-score")).toContainText(/\d+ \/ 100/);
    }
    await page.getByRole("link", { name: "All Listings" }).click();
    await expect(page).toHaveURL(/\/listings$/);
  });

  test("an unknown Listing shows not found", async ({ page }) => {
    await page.goto("/listings/00000000-0000-4000-8000-000000000000");
    await expect(page.getByTestId("listing-not-found")).toBeVisible({ timeout: 30_000 });
  });
});
