// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import { SETTINGS_HIDDEN_JOBS_PATH, hiddenLine, withoutHidden } from "./hidden-jobs.ts";

test("hidden jobs: unhide drops one, the line names the company and the day", () => {
  const items = [{ listing_id: "a" }, { listing_id: "b" }];
  assert.deepEqual(withoutHidden(items, "a"), [{ listing_id: "b" }]);
  assert.equal(
    hiddenLine({ company: "Acme", hidden_at: "2026-12-03T20:00:00Z" }),
    "Acme · hidden 4 Dec 2026",
  );
  assert.equal(hiddenLine({ company: " ", hidden_at: "bad" }), "");
  assert.equal(SETTINGS_HIDDEN_JOBS_PATH, "/settings/hidden-jobs");
});
