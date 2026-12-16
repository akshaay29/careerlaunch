// The suite's `test`: every test records page errors, console errors and 5xx API answers as
// annotations (they end up in the JSON report and the test log), and an authenticated test
// writes its (possibly refreshed) session cookies back so the next test starts from a live
// session instead of a rotated-out refresh token.
import fs from "node:fs";

import { test as base, expect } from "@playwright/test";

import { hasSessionCookie } from "./auth";
import { API_URL, AUTH_FILE } from "./paths";

type Fixtures = { diagnostics: void; noFeedVisit: void };

/** In a test title: the test may record a feed visit (spec-feed-ux). */
export const RECORDS_VISIT_TAG = "@records-visit";

export const test = base.extend<Fixtures>({
  // spec-feed-ux: the suite runs against a real account, whose "new since your last visit"
  // baseline must not move because a test opened the feed. Every feed request loses its
  // `record_visit` parameter, except in a test tagged RECORDS_VISIT_TAG.
  noFeedVisit: [
    async ({ page }, provide, testInfo) => {
      if (!testInfo.title.includes(RECORDS_VISIT_TAG)) {
        await page.route(
          (url) => url.pathname.endsWith("/api/v1/feed") && url.searchParams.has("record_visit"),
          async (route) => {
            const url = new URL(route.request().url());
            url.searchParams.delete("record_visit");
            await route.continue({ url: url.toString() });
          },
        );
      }
      await provide();
    },
    { auto: true },
  ],
  diagnostics: [
    async ({ page, context, storageState }, provide, testInfo) => {
      const seen = new Set<string>();
      const note = (type: string, description: string) => {
        const key = `${type}|${description}`;
        if (seen.has(key)) return;
        seen.add(key);
        testInfo.annotations.push({ type, description: description.slice(0, 500) });
      };
      page.on("pageerror", (error) => note("page-error", `${error.name}: ${error.message}`));
      page.on("console", (msg) => {
        if (msg.type() === "error") note("console-error", `${msg.text()} @ ${page.url()}`);
      });
      page.on("response", (response) => {
        if (response.url().startsWith(API_URL) && response.status() >= 500) {
          note("api-5xx", `${response.status()} ${response.request().method()} ${response.url()}`);
        }
      });

      await provide();

      // Our own failure screenshot, with the signed-in email and the login fields masked
      // (Playwright's automatic screenshot cannot mask).
      if (testInfo.status !== testInfo.expectedStatus && !page.isClosed()) {
        const file = testInfo.outputPath("failure.png");
        try {
          await page.screenshot({
            path: file,
            timeout: 10_000,
            mask: [
              page.locator(
                '[data-tour="account-menu"], [data-slot="dropdown-menu-label"], input[type="email"], input[type="password"]',
              ),
            ],
          });
          testInfo.attachments.push({ name: "screenshot", path: file, contentType: "image/png" });
        } catch {
          // No screenshot (page gone).
        }
      }

      if (storageState !== AUTH_FILE) return;
      try {
        const cookies = await context.cookies();
        if (!hasSessionCookie(cookies)) return;
        const saved = JSON.parse(fs.readFileSync(AUTH_FILE, "utf8")) as { origins: unknown[] };
        fs.writeFileSync(AUTH_FILE, JSON.stringify({ cookies, origins: saved.origins }, null, 2));
      } catch {
        // Keep the old file.
      }
    },
    { auto: true },
  ],
});

export { expect };
