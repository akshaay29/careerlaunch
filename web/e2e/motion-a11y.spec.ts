// Area 12: reduced motion and a few accessibility basics. Console and page errors are
// collected for every test by the shared fixture (see support/fixtures.ts).
import { expect, test } from "./support/fixtures";
import { expectCardsSettled } from "./support/ui";

test.describe("prefers-reduced-motion: reduce", () => {
  test.use({ colorScheme: "light" });

  test.beforeEach(async ({ page }) => {
    await page.emulateMedia({ reducedMotion: "reduce" });
  });

  test("landing content is fully shown", async ({ browser }) => {
    const context = await browser.newContext({ reducedMotion: "reduce", storageState: { cookies: [], origins: [] } });
    const page = await context.newPage();
    await page.goto("/");
    await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
    const cards = page.locator('section[aria-labelledby="features-title"] li');
    await expect(cards).toHaveCount(4);
    for (const card of await cards.all()) {
      await card.scrollIntoViewIfNeeded();
      await expect(card).toHaveCSS("opacity", "1");
    }
    await context.close();
  });

  test("dashboard, feed, tracker board and settings render", async ({ page }) => {
    await page.goto("/dashboard");
    await expectCardsSettled(page);
    await page.goto("/feed?below=1");
    await expect(page.getByTestId("feed").or(page.getByTestId("feed-setup-needed"))).toBeVisible({ timeout: 45_000 });
    await page.goto("/tracker?view=board");
    await expect(page.getByTestId("tracker-board")).toBeVisible({ timeout: 45_000 });
    await page.goto("/settings");
    await expect(page.getByTestId("settings-hub")).toBeVisible();
  });
});

test.describe("accessibility basics", () => {
  test("skip link, landmarks and the current nav item", async ({ page }) => {
    await page.goto("/feed");
    await page.keyboard.press("Tab");
    const skip = page.getByRole("link", { name: "Skip to content" });
    await expect(skip).toBeFocused();
    await expect(skip).toHaveAttribute("href", "#main");
    await expect(page.getByRole("main")).toBeVisible();
    await expect(page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Feed" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  test("every page has one h1 and labelled form fields (sampled pages)", async ({ page }) => {
    for (const path of ["/dashboard", "/feed", "/listings", "/tracker?view=list", "/settings/preferences"]) {
      await page.goto(path);
      await expect(page.getByRole("heading", { level: 1 })).toHaveCount(1, { timeout: 30_000 });
      await page.waitForTimeout(1500);
      const unlabelled = await page.evaluate(() =>
        Array.from(document.querySelectorAll("main input:not([type=hidden]), main select, main textarea"))
          .filter((el) => {
            const e = el as HTMLInputElement;
            if (e.getAttribute("aria-hidden") === "true" || e.type === "file") return false;
            const byLabel = e.labels && e.labels.length > 0;
            return !byLabel && !e.getAttribute("aria-label") && !e.getAttribute("aria-labelledby");
          })
          .map((el) => `${el.tagName.toLowerCase()}#${el.id || "?"}`),
      );
      expect(unlabelled, `unlabelled fields on ${path}`).toEqual([]);
    }
  });
});
