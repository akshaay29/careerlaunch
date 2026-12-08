// Area 11: onboarding pages render; nothing is submitted.
import { expect, test } from "./support/fixtures";

test.describe("onboarding (no changes submitted)", () => {
  test("/onboarding shows the step indicator at Consent", async ({ page }) => {
    await page.goto("/onboarding");
    await expect(page.getByRole("heading", { level: 1, name: "Welcome to CareerLaunch" })).toBeVisible();
    await expect(page.locator('[aria-current="step"]')).toContainText("Consent");
    await expect(page.getByTestId("onboarding-continue").or(page.locator("main form, main section").first())).toBeVisible({ timeout: 30_000 });
  });

  test("/onboarding?step=apify opens the Apify step", async ({ page }) => {
    await page.goto("/onboarding?step=apify");
    // While the page streams in, a hidden copy can briefly exist: use the visible one.
    await expect(page.locator('[data-testid="onboarding-apify"]:visible')).toBeVisible({ timeout: 30_000 });
    await expect(page.locator('[aria-current="step"]')).toContainText("Apify");
    await expect(page.getByTestId("onboarding-skip-apify").or(page.getByTestId("onboarding-finish"))).toBeVisible();
  });
});
