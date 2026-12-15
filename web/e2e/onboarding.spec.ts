// Area 11: onboarding pages render; nothing is submitted.
import { expect, test } from "./support/fixtures";

test.describe("onboarding (no changes submitted)", () => {
  test("/onboarding shows the step indicator at Consent", async ({ page }) => {
    await page.goto("/onboarding");
    await expect(page.getByRole("heading", { level: 1, name: "Welcome to CareerLaunch" })).toBeVisible();
    await expect(page.locator('[aria-current="step"]')).toContainText("Consent");
    // While the page streams in, a hidden copy of the step can briefly exist: use the visible one.
    await expect(page.locator('[data-testid="onboarding-continue"]:visible').or(page.locator("main form:visible, main section:visible")).first()).toBeVisible({ timeout: 30_000 });
  });

  test("/onboarding?step=apify opens the Apify step", async ({ page }) => {
    await page.goto("/onboarding?step=apify");
    // While the page streams in, a hidden copy can briefly exist: use the visible one.
    await expect(page.locator('[data-testid="onboarding-apify"]:visible')).toBeVisible({ timeout: 30_000 });
    await expect(page.locator('[aria-current="step"]')).toContainText("Apify");
    await expect(page.getByTestId("onboarding-skip-apify").or(page.getByTestId("onboarding-finish"))).toBeVisible();
  });

  test("the Preferences step offers the experience, unstated, batch and graduation year fields", async ({ page }) => {
    await page.goto("/onboarding?step=apify");
    const apify = page.locator('[data-testid="onboarding-apify"]:visible');
    await expect(apify).toBeVisible({ timeout: 30_000 });
    await page.waitForFunction(() =>
      [...document.querySelectorAll("button")].some(
        (b) => b.textContent?.includes("Back to Preferences") && Object.keys(b).some((k) => k.startsWith("__reactProps")),
      ),
    );
    await page.getByRole("button", { name: "Back to Preferences" }).click();
    const step = page.locator('[data-testid="onboarding-preferences"]:visible');
    await expect(step).toBeVisible();
    await expect(page.locator('[aria-current="step"]')).toContainText("Preferences");
    const form = step.getByTestId("preferences");
    await expect(form).toBeVisible({ timeout: 30_000 });
    const experience = form.getByLabel("Experience", { exact: true });
    await expect(experience.locator("option")).toHaveText([
      "Any experience",
      "Fresher (0 years)",
      "Up to 1 year",
      "Up to 2 years",
      "Up to 3 years",
    ]);
    await expect(form.getByLabel("Hide jobs that don't state experience")).toBeVisible();
    await expect(form.getByLabel(/Only show jobs open to my graduation year/)).toBeVisible();
    await expect(form.getByRole("textbox", { name: "Graduation year" })).toBeVisible();
    await expect(form.getByRole("button", { name: "Save and continue" })).toBeEnabled();
  });
});
