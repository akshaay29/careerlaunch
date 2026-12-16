// Area 10: Settings pages. Read-only: nothing is saved, uploaded, deleted or revoked here.
// The one exception: the Preferences level fields test saves changes and restores them exactly.
import { apiFor } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { hydrated } from "./support/ui";

const PREF_FIELDS = [
  "role_titles",
  "locations",
  "job_types",
  "batch_year",
  "cgpa",
  "degree",
  "degree_other",
  "work_authorisation",
  "threshold",
  "alert_frequency",
  "timezone",
  "experience_max_years",
  "hide_unstated_experience",
  "batch_filter",
];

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
      ["Job sources", "/settings/job-sources"],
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

  test("experience, unstated, batch and graduation year: set → saved → restored", async ({ page, context }) => {
    const api = await apiFor(context);
    const before = await (await api.get("/api/v1/preferences")).json();
    const pick = (p: Record<string, unknown>) => Object.fromEntries(PREF_FIELDS.map((k) => [k, p[k]]));
    try {
      await page.goto("/settings/preferences");
      const form = page.getByTestId("preferences");
      await expect(form).toBeVisible({ timeout: 30_000 });
      await hydrated(page, '[data-testid="preferences-save"]');
      const experience = form.getByLabel("Experience", { exact: true });
      const hide = form.getByLabel("Hide jobs that don't state experience");
      const batch = form.getByLabel(/Only show jobs open to my graduation year/);
      const year = form.getByRole("textbox", { name: "Graduation year" });

      // The form shows the stored values.
      await expect(experience).toHaveValue(before.experience_max_years === null ? "" : String(before.experience_max_years));
      await expect(hide).toBeChecked({ checked: before.hide_unstated_experience });
      await expect(batch).toBeChecked({ checked: before.batch_filter });
      await expect(year).toHaveValue(before.batch_year === null ? "" : String(before.batch_year));

      const newExperience = before.experience_max_years === 1 ? 2 : 1;
      const newYear = before.batch_year === 2026 ? 2027 : 2026;
      await experience.selectOption(String(newExperience));
      await hide.setChecked(!before.hide_unstated_experience);
      await batch.setChecked(!before.batch_filter);
      await year.fill(String(newYear));
      await page.getByTestId("preferences-save").click();
      await expect(form.getByRole("status").filter({ hasText: "Saved." })).toBeVisible({ timeout: 30_000 });

      const saved = await (await api.get("/api/v1/preferences")).json();
      expect(saved.experience_max_years).toBe(newExperience);
      expect(saved.hide_unstated_experience).toBe(!before.hide_unstated_experience);
      expect(saved.batch_filter).toBe(!before.batch_filter);
      expect(saved.batch_year).toBe(newYear);

      await page.reload();
      await expect(form).toBeVisible({ timeout: 30_000 });
      await expect(experience).toHaveValue(String(newExperience));
      await expect(hide).toBeChecked({ checked: !before.hide_unstated_experience });
      await expect(batch).toBeChecked({ checked: !before.batch_filter });
      await expect(year).toHaveValue(String(newYear));
    } finally {
      const res = await api.put("/api/v1/preferences", { data: pick(before) });
      const after = await (await api.get("/api/v1/preferences")).json();
      const same = JSON.stringify(pick(after)) === JSON.stringify(pick(before));
      test.info().annotations.push({
        type: "restore",
        description: `experience ${before.experience_max_years}, unstated ${before.hide_unstated_experience}, batch filter ${before.batch_filter}, year ${before.batch_year} -> restored (PUT ${res.status()}, all fields equal: ${same})`,
      });
      await api.dispose();
      expect(same, "Preferences restored exactly").toBe(true);
    }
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

  test("settings pages do not overflow the phone screen sideways @mobile", async ({ page, isMobile }) => {
    test.skip(!isMobile, "Phone layout is checked on the mobile project.");
    // The Skills page was 665 px wide on a 412 px phone (long resume lines did not wrap).
    for (const [path, ready] of [
      ["/settings/skills", "skill-profile"],
      ["/settings/preferences", null],
      ["/settings/resumes", "resume-manager"],
      ["/settings/documents", null],
      ["/settings/provider-key", "provider-key"],
    ] as const) {
      await page.goto(path);
      if (ready) await expect(page.getByTestId(ready)).toBeVisible({ timeout: 30_000 });
      else await expect(page.getByRole("heading", { level: 1 })).toBeVisible({ timeout: 30_000 });
      await page.waitForTimeout(1000);
      const m = await page.evaluate(() => ({
        screen: Math.round(window.visualViewport?.width ?? window.innerWidth),
        document: document.documentElement.scrollWidth,
      }));
      test.info().annotations.push({ type: "note", description: `${path}: ${JSON.stringify(m)}` });
      expect(m.document, `${path} width on a ${m.screen}px screen`).toBeLessThanOrEqual(m.screen);
    }
  });

  test("Skill Profile shows no PDF glyph codes", async ({ page }) => {
    await page.goto("/settings/skills");
    await expect(page.getByTestId("skill-profile")).toBeVisible({ timeout: 30_000 });
    for (const id of ["education", "experience"]) {
      const list = page.getByTestId(id);
      if (await list.count()) await expect(list).not.toContainText(/\(cid:\d+\)/);
    }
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
