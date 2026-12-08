// Area 2: email/password login, a wrong password, and logout (then back in for the rest).
import fs from "node:fs";

import { hasSessionCookie, submitLogin, uiLogin } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { AUTH_FILE } from "./support/paths";
import { openAccountMenu } from "./support/ui";

test.describe("login", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("email/password login lands on the dashboard", async ({ page }) => {
    await page.goto("/login?next=%2Fdashboard");
    await submitLogin(page);
    await expect(page).toHaveURL(/\/dashboard/, { timeout: 45_000 });
    await expect(page.locator('[data-tour="account-menu"]')).toHaveAttribute(
      "aria-label",
      /^Account menu, .+@.+/,
    );
  });

  test("a wrong password is refused with a message", async ({ page }) => {
    await page.goto("/login");
    await page.waitForFunction(() => {
      const el = document.querySelector("#login-email");
      return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
    });
    // A made-up account, so the real one never collects failed attempts.
    await page.getByLabel("Email").fill("e2e-nobody@example.com");
    await page.getByLabel("Password").fill("not-the-password"); // ggignore -- fake test password
    await page.getByRole("button", { name: "Log in", exact: true }).click();
    await expect(page.locator("#login-error")).toHaveText("Wrong email or password.");
    await expect(page).toHaveURL(/\/login/);
  });
});

test.describe("logout", () => {
  test("Log out from the account menu signs out; logging back in works", async ({
    page,
    context,
    isMobile,
  }) => {
    await page.goto("/dashboard");
    try {
      const menu = await openAccountMenu(page, isMobile);
      await menu.getByRole("menuitem", { name: "Log out" }).click();
      await expect(page).toHaveURL(/\/login$/, { timeout: 30_000 });
      expect(hasSessionCookie(await context.cookies())).toBe(false);
      await page.goto("/tracker");
      await expect(page).toHaveURL(/\/login\?next=%2Ftracker$/);
    } finally {
      // Back in, and the new session becomes the one the rest of the suite uses.
      await context.clearCookies();
      await uiLogin(page);
      await expect(page).toHaveURL(/\/dashboard/);
      const saved = JSON.parse(fs.readFileSync(AUTH_FILE, "utf8")) as { origins: unknown[] };
      fs.writeFileSync(
        AUTH_FILE,
        JSON.stringify({ cookies: await context.cookies(), origins: saved.origins }, null, 2),
      );
    }
  });
});
