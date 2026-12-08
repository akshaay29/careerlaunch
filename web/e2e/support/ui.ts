import { type Locator, type Page, expect } from "@playwright/test";

/** Waits until the element matching `selector` has been hydrated by React. */
export async function hydrated(page: Page, selector: string) {
  await page.waitForFunction((sel) => {
    const el = document.querySelector(sel);
    return el !== null && Object.keys(el).some((k) => k.startsWith("__reactProps"));
  }, selector);
}

/** The account menu: the desktop "Account menu, <email>" button, or the mobile "Open menu". */
export async function openAccountMenu(page: Page, isMobile: boolean): Promise<Locator> {
  // By role: a streamed-in page can briefly hold a hidden copy of the header.
  const trigger = isMobile
    ? page.getByRole("button", { name: "Open menu" })
    : page.getByRole("button", { name: /^Account menu/ });
  await hydrated(page, isMobile ? '[data-tour="nav-menu"]' : '[data-tour="account-menu"]');
  await trigger.click();
  const menu = page.getByRole("menu");
  await expect(menu).toBeVisible();
  return menu;
}

/** The newest toast with `text` (success or error). */
export function toast(page: Page, text: string | RegExp): Locator {
  return page.locator('[data-testid^="toast-"]').filter({ hasText: text }).last();
}

/** A date `days` from today as YYYY-MM-DD (local time). */
export function isoDateIn(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** No dashboard card is still in its skeleton. */
export async function expectCardsSettled(page: Page) {
  await expect(page.getByTestId("dashboard")).toBeVisible({ timeout: 45_000 });
  await expect(page.locator('[data-testid="dashboard"] [data-card-loading]')).toHaveCount(0, {
    timeout: 45_000,
  });
}
