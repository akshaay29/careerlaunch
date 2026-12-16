// spec-personal-sources: Settings → Job sources. Read-only: it runs on the owner's real
// account, so no switch is clicked (a paid source would start Apify runs on their key, and
// turning one off would expire their jobs from it). The page must match the API, so the API of
// the release under test (with Indeed in its source list) must be deployed before this runs.
import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";

type Source = {
  source: string;
  label: string;
  enabled: boolean;
  paid: boolean;
  incremental: boolean;
  hit_limit: boolean;
};

test.describe("personal sources", () => {
  // Guard: this spec must never change anything. Any write to any API endpoint from the page
  // fails the test before it reaches the server.
  test.beforeEach(async ({ page }) => {
    await page.route("**/api/v1/**", async (route) => {
      const method = route.request().method();
      if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
        await route.abort();
        throw new Error(`personal-sources e2e must not write: ${method} ${route.request().url()}`);
      }
      await route.continue();
    });
  });

  test("Settings lists the job sources page", async ({ page }) => {
    await page.goto("/settings");
    await expect(
      page.getByTestId("settings-hub").getByRole("link", { name: /^Job sources/ }),
    ).toHaveAttribute("href", "/settings/job-sources");
  });

  test("each source shows its switch, who pays and the estimate (nothing toggled)", async ({
    page,
    context,
  }) => {
    const api = await apiFor(context);
    const res = await api.get("/api/v1/personal-sources");
    expect(res.status()).toBe(200);
    const { sources } = (await res.json()) as { sources: Source[] };
    expect(sources.map((s) => s.source)).toEqual(["naukri", "wellfound", "indeed", "unstop"]);

    await page.goto("/settings/job-sources");
    await expect(page.getByRole("heading", { level: 1, name: "Job sources" })).toBeVisible();
    const list = page.getByTestId("personal-sources");
    await expect(list).toBeVisible({ timeout: 30_000 });
    await expect(list.getByText(/shown only to you/)).toBeVisible();
    for (const source of sources) {
      const row = page.getByTestId(`personal-source-${source.source}`);
      await expect(row.getByText(source.label, { exact: true })).toBeVisible();
      const toggle = page.getByTestId(`personal-source-${source.source}-switch`);
      await expect(toggle).toHaveAttribute("aria-checked", String(source.enabled));
      await expect(row.getByText(source.paid ? /costs money/ : /^Free:/)).toBeVisible();
    }
    // Only new jobs are paid for: Naukri, Wellfound and Indeed are incremental, Unstop is not.
    for (const source of sources) {
      expect(source.incremental).toBe(source.source !== "unstop");
      const note = page.getByTestId(`personal-source-${source.source}-hit-limit`);
      await expect(note).toHaveCount(source.enabled && source.hit_limit ? 1 : 0);
    }
    await expect(page.getByTestId("personal-sources-estimate")).toContainText(/about \$\d+\.\d{2} a month/);

    // Still as it was: the page changed nothing.
    const after = (await (await api.get("/api/v1/personal-sources")).json()) as { sources: Source[] };
    expect(after.sources.map((s) => s.enabled)).toEqual(sources.map((s) => s.enabled));
  });
});
