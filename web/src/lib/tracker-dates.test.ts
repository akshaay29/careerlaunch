// spec-fresher-polish: my own deadline and follow-up date on a saved job.
// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  BACK_TO_TRACKER_LABEL,
  deadlineKindLabel,
  maxPersonalDate,
  personalDatesChanged,
  personalDatesLine,
  personalDatesPayload,
} from "./tracker.ts";

test("personal dates: payload, change detection and limits", () => {
  assert.deepEqual(personalDatesPayload("2026-12-20", ""), {
    personal_deadline: "2026-12-20",
    follow_up_on: null,
  });
  const saved = { personal_deadline: "2026-12-20", follow_up_on: null };
  assert.equal(personalDatesChanged(saved, "2026-12-20", ""), false);
  assert.equal(personalDatesChanged(saved, "", ""), true);
  assert.equal(maxPersonalDate("2026-12-16"), "2031-12-16");
  assert.equal(maxPersonalDate("2028-02-29"), "2033-02-28");
  assert.equal(maxPersonalDate("bad"), "");
});

test("personal dates read as kinds on the dashboard and a line in the Tracker", () => {
  assert.equal(deadlineKindLabel("listing"), "Apply by");
  assert.equal(deadlineKindLabel("personal"), "Your deadline");
  assert.equal(deadlineKindLabel("follow_up"), "Follow up");
  const format = (value: string) => `<${value}>`;
  assert.equal(
    personalDatesLine({ personal_deadline: "2026-12-20", follow_up_on: "2026-12-18" }, format),
    "Your deadline <2026-12-20> · Follow up <2026-12-18>",
  );
  assert.equal(personalDatesLine({ personal_deadline: null, follow_up_on: null }, format), null);
  assert.equal(BACK_TO_TRACKER_LABEL, "Back to Tracker");
});
