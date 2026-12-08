// Area 10: Settings pages. Read-only: nothing is saved, uploaded, deleted or revoked here.
import { expect, test } from "./support/fixtures";

test.describe("settings", () => {
  test("hub lists every settings page", async ({ page }) => {
    await page.goto("/settings");
    await expect(page.getByRole("heading", { level: 1, name: "Settings" })).toBeVisible();
    const hub = page.getByTestId("settings-hub");
    for (const [title, href] of [
      ["My feed", "/feed"],
      ["Listings", "/listings"],
      ["My Tracker", "/tracker"],
      ["Jobs you added", "/settings/added-jobs"],
      ["Consent", "/settings/consent"],
      ["Apify connection", "/settings/provider-key"],
      ["Resumes", "/settings/resumes"],
      ["Documents", "/settings/documents"],
      ["Skill Profile", "/settings/skills"],
      ["Preferences", "/settings/preferences"],
      ["Account", "/settings/account"],
    ] as const) {
      await expect(hub.getByRole("link", { name: new RegExp(`^${title}`) })).toHaveAttribute("href", href);
    }
  });

  test("Preferences loads the saved values and hints (not saved)", async ({ page }) => {
    await page.goto("/settings/preferences");
    const form = page.getByTestId("preferences");
    await expect(form).toBeVisible({ timeout: 30_000 });
    await expect(form.getByText(/^Match Score threshold: \d+$/)).toBeVisible();
    await expect(page.getByTestId("preferences-threshold-typical")).toBeVisible();
    await expect(form.getByText(/Leave empty for any role\./)).toBeVisible();
    await expect(form.getByText(/Your day, digests and reminders follow this time zone\./)).toBeVisible();
    await expect(page.getByTestId("preferences-save")).toBeEnabled();
  });

  test("Skill Profile shows the skills (read-only)", async ({ page }) => {
    await page.goto("/settings/skills");
    await expect(page.getByTestId("skill-profile")).toBeVisible({ timeout: 30_000 });
    // The status line shows only while it has something to say (e.g. still reading).
    const status = page.getByTestId("skill-status");
    if (await status.count()) await expect(status).not.toBeEmpty();
    const chips = page.getByTestId("skill-chips");
    if (await chips.count()) await expect(chips.getByRole("listitem").first()).toBeVisible();
    await expect(page.getByTestId("skill-input")).toBeVisible();
  });

  test("Resumes page renders", async ({ page }) => {
    await page.goto("/settings/resumes");
    await expect(page.getByRole("heading", { level: 1, name: "Resumes" })).toBeVisible();
    await expect(page.getByTestId("resume-manager")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("resume-file")).toBeAttached();
    await expect(page.getByTestId("resume-error")).toHaveCount(0);
  });

  test("Documents page renders", async ({ page }) => {
    await page.goto("/settings/documents");
    await expect(page.getByRole("heading", { level: 1, name: "Documents" })).toBeVisible();
    await expect(page.getByTestId("document-manager")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("document-file")).toBeAttached();
    await expect(page.getByTestId("document-error")).toHaveCount(0);
  });

  test("Consent page shows each purpose's state (not changed)", async ({ page }) => {
    await page.goto("/settings/consent");
    await expect(page.getByRole("heading", { level: 1, name: "Consent" })).toBeVisible();
    const cards = page.locator('[data-testid^="consent-status-"]');
    await expect(cards.first()).toBeVisible({ timeout: 30_000 });
    const states: string[] = [];
    for (const el of await cards.all()) states.push(`${await el.getAttribute("data-testid")}: ${(await el.innerText()).trim()}`);
    test.info().annotations.push({ type: "note", description: `Consent states: ${states.join("; ")}` });
    await expect(page.getByTestId("rights-notice")).toBeVisible();
  });

  test("Apify connection page shows the setup steps (no key saved)", async ({ page }) => {
    await page.goto("/settings/provider-key");
    await expect(page.getByRole("heading", { level: 1, name: "Connect Apify" })).toBeVisible();
    await expect(page.getByTestId("provider-key-steps")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("provider-key-steps").getByRole("listitem").first()).toBeVisible();
    await expect(page.getByTestId("provider-key")).toBeVisible();
  });

  test("Account page renders (nothing deleted)", async ({ page }) => {
    await page.goto("/settings/account");
    await expect(page.getByRole("heading", { level: 1, name: "Account" })).toBeVisible();
    await expect(page.getByTestId("delete-account")).toBeVisible({ timeout: 30_000 });
  });
});
