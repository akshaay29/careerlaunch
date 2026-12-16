// spec-apify-key-pool (web): Settings -> Apify connection lists the key pool. Read-only: it runs
// on the owner's real account, so no key is added, renamed, switched, re-checked, capped or
// removed (re-checking and adding call Apify). The page must match the API, so the API with the
// key pool (v1.0.16) must be deployed before this spec is run.
import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";

type Key = {
  id: string;
  label: string;
  last4: string;
  enabled: boolean;
  status: string;
  is_primary: boolean;
};
type Pool = { keys: Key[]; max_keys: number; usable_keys: number; next_key_id: string | null };

test.describe("apify key pool", () => {
  // Guard: this spec must never change anything. Any write to any API endpoint from the page
  // (keys, spend caps, refresh, personal sources, consents) fails the test before it reaches
  // the server.
  test.beforeEach(async ({ page }) => {
    await page.route("**/api/v1/**", async (route) => {
      const method = route.request().method();
      if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
        await route.abort();
        throw new Error(`provider-keys e2e must not write: ${method} ${route.request().url()}`);
      }
      await route.continue();
    });
  });

  test("the list and the add form match the API (nothing changed)", async ({ page, context }) => {
    const api = await apiFor(context);
    const res = await api.get("/api/v1/provider-keys");
    expect(res.status()).toBe(200);
    const pool = (await res.json()) as Pool;
    expect(pool.max_keys).toBeGreaterThanOrEqual(1);

    await page.goto("/settings/provider-key");
    await expect(page.getByRole("heading", { level: 1, name: "Connect Apify" })).toBeVisible();
    const card = page.getByTestId("provider-key");
    await expect(card).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("provider-key-steps")).toBeVisible();

    if (pool.keys.length === 0) {
      await expect(page.getByTestId("provider-keys-empty")).toBeVisible();
    } else {
      const rows = page.getByTestId("provider-key-row");
      await expect(rows).toHaveCount(pool.keys.length);
      for (const [i, key] of pool.keys.entries()) {
        const row = rows.nth(i);
        await expect(row.getByTestId("provider-key-label")).toHaveText(key.label);
        await expect(row.getByText(`••••${key.last4}`)).toBeVisible();
        await expect(row.getByTestId("provider-key-status")).not.toBeEmpty();
        await expect(row.getByTestId("provider-key-spend")).toContainText(/spent of USD/);
        // Every action is offered; none is clicked.
        for (const name of ["Rename", "Disable|Enable", "Re-check", "Change the monthly cap", "Replace the token", "Remove"]) {
          await expect(row.getByRole("button", { name: new RegExp(`^(${name})`) }).first()).toBeVisible();
        }
      }
      await expect(page.getByTestId("provider-keys-summary")).toContainText(/can run/);
    }

    // The add form: shown at once for a first key, behind "Add another key" otherwise, and
    // not at all when the pool is full or the Student has not agreed to provider runs.
    const consentFirst = await page.getByTestId("provider-key-consent-first").count();
    if (consentFirst === 0 && pool.keys.length < pool.max_keys) {
      if (pool.keys.length > 0) await page.getByTestId("provider-key-add-open").click();
      const form = page.getByTestId("provider-key-add-form");
      await expect(form).toBeVisible();
      await expect(form.getByLabel(/^Label/)).toBeVisible();
      const token = form.getByLabel("Apify token");
      await expect(token).toHaveAttribute("type", "password");
      await expect(page.getByTestId("provider-key-terms-note")).toContainText(
        "Use only Apify accounts you own",
      );
      // Not submitted: the field stays empty and the pool is as it was.
      await expect(token).toHaveValue("");
    } else if (pool.keys.length >= pool.max_keys) {
      await expect(page.getByTestId("provider-key-limit")).toBeVisible();
    }

    const after = (await (await api.get("/api/v1/provider-keys")).json()) as Pool;
    expect(after.keys.map((k) => [k.id, k.label, k.enabled, k.status])).toEqual(
      pool.keys.map((k) => [k.id, k.label, k.enabled, k.status]),
    );
  });

  test("the Apify connection page does not overflow a phone sideways @mobile", async ({ page, isMobile }) => {
    test.skip(!isMobile, "Phone layout is checked on the mobile project.");
    await page.goto("/settings/provider-key");
    await expect(page.getByTestId("provider-key")).toBeVisible({ timeout: 30_000 });
    await page.waitForTimeout(1000);
    const m = await page.evaluate(() => ({
      screen: Math.round(window.visualViewport?.width ?? window.innerWidth),
      document: document.documentElement.scrollWidth,
    }));
    expect(m.document, `width on a ${m.screen}px screen`).toBeLessThanOrEqual(m.screen);
  });
});
