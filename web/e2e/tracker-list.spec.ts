// Area 8: the Tracker list, its filters and one Application's page, all on a throwaway
// external Application created through "Add external job" (and deleted afterwards).
import { expect, test } from "./support/fixtures";
import { THROWAWAY_COMPANY } from "./support/paths";
import { type Created, cleanupApp, createThrowaway } from "./support/throwaway";
import { expectCardsSettled, isoDateIn } from "./support/ui";

test.describe.configure({ mode: "serial" });

let app: Created | null = null;

test.afterAll(async ({ browser }) => {
  if (!app) return;
  const context = await browser.newContext({ storageState: test.info().project.use.storageState });
  const page = await context.newPage();
  await page.goto("/dashboard"); // refreshes the session cookie if needed
  await cleanupApp(page, app.id);
  await context.close();
});

test("Add external job creates an Application", async ({ page }) => {
  await page.goto("/tracker");
  await page.getByTestId("add-external-job-link").click();
  await expect(page).toHaveURL(/\/tracker\/new$/);
  app = await createThrowaway(page, "list", { deadline: isoDateIn(10) });
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(app.title);
  await expect(page.getByTestId("application-status")).toHaveText("Saved");
  await expect(page.getByTestId("application-added-by-you")).toBeVisible();
  await expect(page.getByTestId("application-history").getByRole("listitem")).toHaveCount(1);
});

test("list view filters by Status and company", async ({ page }) => {
  test.skip(!app, "No throwaway Application.");
  await page.goto("/tracker?view=list");
  const row = page.getByTestId(`application-${app!.id}`);
  await expect(row).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("tracker-count")).toContainText(/\d+ Applications?/);
  const filters = page.getByTestId("tracker-filters");

  await filters.getByLabel("Applied", { exact: true }).check();
  await filters.getByRole("button", { name: "Apply" }).click();
  await expect(page).toHaveURL(/status=applied/);
  await expect(row).toBeHidden();

  await filters.getByLabel("Saved", { exact: true }).check();
  await filters.getByRole("button", { name: "Apply" }).click();
  await expect(page).toHaveURL(/status=saved&status=applied/);
  await expect(row).toBeVisible();

  await filters.getByRole("button", { name: "Clear" }).click();
  await expect(page).not.toHaveURL(/status=/);
  // Clear re-renders the bar from the URL: wait for that before typing.
  await expect(filters.getByLabel("Applied", { exact: true })).not.toBeChecked();
  await expect(async () => {
    await filters.getByLabel("Company").fill(THROWAWAY_COMPANY);
    await filters.getByRole("button", { name: "Apply" }).click();
    await expect(page).toHaveURL(/company=E2E\+Test\+Co|company=E2E%20Test%20Co/, { timeout: 3_000 });
  }).toPass({ timeout: 20_000 });
  await expect(row).toBeVisible();
  await expect(page.locator('[data-testid^="application-"]').filter({ hasNotText: THROWAWAY_COMPANY })).toHaveCount(0);

  await filters.getByLabel("Company").fill("no-such-company-e2e");
  await filters.getByRole("button", { name: "Apply" }).click();
  await expect(page.getByTestId("tracker-empty")).toHaveText("No Applications match these filters.");
  await filters.getByRole("button", { name: "Clear" }).click();
  await expect(page).not.toHaveURL(/company=/);
});

test("its deadline shows on the Tracker and the dashboard", async ({ page }) => {
  test.skip(!app, "No throwaway Application.");
  await page.goto("/tracker?view=list");
  await expect(page.getByTestId("upcoming-deadlines")).toContainText(app!.title, { timeout: 30_000 });
  await page.goto("/dashboard");
  await expectCardsSettled(page);
  const card = page.getByTestId("dashboard-deadlines");
  await expect(card.getByRole("link", { name: app!.title })).toHaveAttribute("href", `/tracker/${app!.id}`);
  await expect(card).toContainText(/in 1[0-9] days|in \d+ days/);
});

test("notes are saved and kept after a reload", async ({ page }) => {
  test.skip(!app, "No throwaway Application.");
  await page.goto(`/tracker/${app!.id}`);
  await expect(page.getByTestId("application")).toBeVisible({ timeout: 30_000 });
  const note = `E2E note ${Date.now()}`;
  const notes = page.getByLabel("Notes");
  await notes.fill(note);
  const save = page.getByRole("button", { name: "Save", exact: true });
  await save.click();
  await expect(save).toHaveText("Save", { timeout: 20_000 });
  await page.reload();
  await expect(page.getByLabel("Notes")).toHaveValue(note, { timeout: 30_000 });
});

test("Status buttons move it; Offer asks first and is final", async ({ page }) => {
  test.skip(!app, "No throwaway Application.");
  await page.goto(`/tracker/${app!.id}`);
  const status = page.getByTestId("application-status");
  await expect(status).toHaveText("Saved", { timeout: 30_000 });
  const history = page.getByTestId("application-history").getByRole("listitem");

  await page.getByRole("button", { name: "Mark as applied" }).click();
  await expect(status).toHaveText("Applied");
  await expect(history).toHaveCount(2);

  await page.getByRole("button", { name: "Interview" }).click();
  await expect(status).toHaveText("Interview");

  // Offer asks for confirmation; Cancel leaves it.
  await page.getByRole("button", { name: "Offer" }).click();
  const dialog = page.getByRole("alertdialog", { name: "Mark as Offer?" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toBeHidden();
  await expect(status).toHaveText("Interview");

  await page.getByRole("button", { name: "Rejected" }).click();
  await expect(status).toHaveText("Rejected");
  // Rejected reopens to the Status it came from.
  await page.getByRole("button", { name: "Reopen" }).click();
  await expect(status).toHaveText("Interview");

  await page.getByRole("button", { name: "Offer" }).click();
  await dialog.getByRole("button", { name: "Offer" }).click();
  await expect(status).toHaveText("Offer");
  await expect(page.getByText("Move this Application to:")).toHaveCount(0);
  await expect(history).toHaveCount(6);
  await expect(history.first()).toContainText("Offer");
});
