// Area 7: saving a Listing from the feed creates an Application; the test then deletes that
// Application through its Delete button. The Listing is recorded before Save is pressed, so the
// global teardown deletes its Application even if this test fails half-way.
import { expect, test } from "./support/fixtures";
import { cleanupApp, recordCreated, recordSavedListing } from "./support/throwaway";
import { toast } from "./support/ui";

test("Save a Listing → toast → in the Tracker → Delete it", async ({ page }) => {
  let created: string | null = null;
  try {
    await page.goto("/feed?below=1");
    await expect(page.getByTestId("feed")).toBeVisible({ timeout: 45_000 });
    const unsaved = page
      .locator('article[data-testid^="listing-"]')
      .filter({ has: page.getByTestId("listing-save") });
    await expect(unsaved.first()).toBeVisible();
    // Pin the card by its own test id: once saved it no longer matches `unsaved`.
    const testId = (await unsaved.first().getAttribute("data-testid"))!;
    const listingId = testId.slice("listing-".length);
    const card = page.getByTestId(testId);
    const title = (await card.getByRole("heading").innerText()).trim();
    await page.waitForFunction(
      (id) => {
        const el = document.querySelector(`[data-testid="${id}"] [data-testid="listing-save"]`);
        return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
      },
      testId,
    );
    recordSavedListing(listingId);
    await card.getByTestId("listing-save").click();

    const saved = toast(page, "Saved to your Tracker.");
    await expect(saved).toBeVisible({ timeout: 20_000 });
    const open = card.getByTestId("listing-saved");
    await expect(open).toHaveText(/Saved · Open/);
    const href = (await open.getAttribute("href"))!;
    created = /\/tracker\/([0-9a-f-]{36})/.exec(href)![1];
    recordCreated({ id: created, title, kind: "saved-listing" });
    await saved.getByRole("button", { name: "Dismiss" }).click();
    await expect(saved).toBeHidden();

    await page.goto("/tracker?view=list");
    const row = page.getByTestId(`application-${created}`);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row).toContainText(title);

    await page.goto(`/tracker/${created}`);
    await expect(page.getByTestId("application")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("application-status")).toHaveText("Saved");
    await page.getByRole("button", { name: "Delete", exact: true }).click();
    const confirm = page.getByRole("alertdialog", { name: "Delete this Application?" });
    await expect(confirm).toBeVisible();
    await confirm.getByRole("button", { name: "Delete" }).click();
    // spec-fresher-polish: back to the Tracker, where the Application was.
    await expect(page).toHaveURL(/\/tracker(\?.*)?$/, { timeout: 30_000 });

    await page.goto(`/tracker/${created}`);
    await expect(page.getByTestId("application-not-found")).toBeVisible({ timeout: 30_000 });
  } finally {
    if (created) await cleanupApp(page, created);
  }
});
