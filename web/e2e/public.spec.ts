// Area 1: public pages and the auth redirects.
import { expect, test } from "./support/fixtures";

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("landing renders the hero, and the feature cards after scrolling @mobile", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1, name: "Land your first role, faster." })).toBeVisible();
    await expect(page.getByText("Internships and early-career jobs")).toBeVisible();
    const nav = page.getByRole("navigation", { name: "Main" });
    await expect(nav.getByRole("link", { name: "Log in" })).toBeVisible();
    await expect(nav.getByRole("link", { name: "Sign up" })).toBeVisible();
    await expect(page.getByRole("link", { name: /Get started/ })).toHaveAttribute("href", "/signup");

    const features = page.getByRole("heading", { level: 2, name: "Everything you need for the search" });
    await features.scrollIntoViewIfNeeded();
    const cards = page.locator('section[aria-labelledby="features-title"] li');
    await expect(cards).toHaveCount(4);
    for (const title of [
      "Ranked feed with explained Match Scores",
      "Skill Profile from your Resume",
      "Track every application",
      "Bring your own Apify key",
    ]) {
      const card = cards.filter({ hasText: title });
      await card.scrollIntoViewIfNeeded();
      await expect(card).toBeVisible();
      // Revealed on scroll: fully opaque once in view.
      await expect(card).toHaveCSS("opacity", "1");
    }
    await expect(page.getByTestId("landing-apify-link")).toHaveText(/Sign up to connect Apify/);
    await expect(page.getByRole("heading", { name: "How it works" })).toBeVisible();
  });

  test("/login renders the form without Google", async ({ page }) => {
    await page.goto("/login");
    await expect(page.getByRole("heading", { name: "Log in to CareerLaunch" })).toBeVisible();
    await expect(page.getByLabel("Email")).toBeVisible();
    await expect(page.getByLabel("Password")).toHaveAttribute("type", "password");
    await expect(page.getByRole("button", { name: "Log in", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /Google/ })).toHaveCount(0);
    await expect(page.getByRole("link", { name: "Sign up" }).last()).toHaveAttribute("href", "/signup");
  });

  test("/signup renders the form without Google", async ({ page }) => {
    await page.goto("/signup");
    await expect(page.locator("#signup-email")).toBeVisible();
    await expect(page.locator("#signup-password")).toHaveAttribute("minlength", "8");
    await expect(page.getByText("At least 8 characters.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Sign up", exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: /Google/ })).toHaveCount(0);
  });

  test("Forgot password? on /login opens /forgot-password (never submitted)", async ({ page }) => {
    await page.goto("/login");
    const link = page.getByRole("link", { name: "Forgot password?" });
    await expect(link).toHaveAttribute("href", "/forgot-password");
    await link.click();
    await expect(page).toHaveURL((url) => url.pathname === "/forgot-password");
    await expect(page).toHaveTitle(/Reset your password/);
    await expect(page.getByText("Reset your password", { exact: true }).first()).toBeVisible();
    // The login form can still be in the DOM during the route transition: use the reset form's own field.
    const email = page.locator("#forgot-email");
    await expect(email).toBeVisible();
    await expect(email).toHaveAttribute("type", "email");
    await expect(email).toHaveAttribute("required", "");
    await expect(page.getByRole("button", { name: "Send reset link" })).toBeEnabled();
    // The form is never submitted (it would email the owner). Back to log in returns.
    await page.getByRole("link", { name: "Back to log in" }).click();
    await expect(page).toHaveURL((url) => url.pathname === "/login");
  });

  test("/reset-password without a recovery session says the link is invalid or expired", async ({ page }) => {
    await page.goto("/reset-password");
    await expect(page).toHaveTitle(/Choose a new password/);
    await expect(page.getByText(/This reset link is invalid or has expired\./)).toBeVisible({ timeout: 20_000 });
    // No password form is offered without a session.
    await expect(page.locator("#reset-password")).toHaveCount(0);
    const again = page.getByRole("link", { name: "Send a new reset link" });
    await expect(again).toHaveAttribute("href", "/forgot-password");
    await again.click();
    await expect(page).toHaveURL((url) => url.pathname === "/forgot-password");
  });

  for (const path of [
    "/dashboard",
    "/feed?below=1",
    "/listings",
    "/tracker?view=board",
    "/settings/preferences",
    "/onboarding",
  ]) {
    test(`protected ${path} redirects to /login?next=`, async ({ page }) => {
      await page.goto(path);
      await expect(page).toHaveURL((url) => url.pathname === "/login");
      const next = new URL(page.url()).searchParams.get("next");
      expect(next).toBe(path);
      await expect(page.getByRole("heading", { name: "Log in to CareerLaunch" })).toBeVisible();
    });
  }
});

test.describe("signed in", () => {
  test("visiting /login goes to /dashboard", async ({ page }) => {
    await page.goto("/login");
    await expect(page).toHaveURL(/\/dashboard$/);
  });

  test("/login?next= is honoured", async ({ page }) => {
    await page.goto("/login?next=%2Ftracker%3Fview%3Dlist");
    await expect(page).toHaveURL(/\/tracker\?view=list$/);
  });

  test("/login?next= to another site is refused", async ({ page }) => {
    await page.goto("/login?next=%2F%2Fevil.example.com");
    await expect(page).toHaveURL(/getcareerlaunch\.vercel\.app\/dashboard$|\/dashboard$/);
  });

  test("/signup and / go to /dashboard", async ({ page }) => {
    await page.goto("/signup");
    await expect(page).toHaveURL(/\/dashboard$/);
    await page.goto("/");
    await expect(page).toHaveURL(/\/dashboard$/);
  });
});
