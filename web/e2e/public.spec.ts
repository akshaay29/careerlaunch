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
