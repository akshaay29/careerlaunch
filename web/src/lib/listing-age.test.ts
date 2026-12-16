// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  ageLabel,
  closesSoonLabel,
  daysAgo,
  isNewSince,
  isOldPosting,
  newSinceMessage,
  oldPostingLabel,
  relativeDays,
} from "./listing-age.ts";

const NOW = Date.parse("2026-12-16T12:00:00Z");
const day = (n: number) => new Date(NOW - n * 86_400_000).toISOString();

test("relative days", () => {
  assert.equal(relativeDays(0), "today");
  assert.equal(relativeDays(1), "yesterday");
  assert.equal(relativeDays(3), "3 days ago");
  assert.equal(relativeDays(20), "2 weeks ago");
  assert.equal(relativeDays(95), "3 months ago");
  // spec-fresher-polish: from 12 months an age is in years ("Posted 87 months ago" was wrong).
  assert.equal(relativeDays(362), "11 months ago");
  assert.equal(relativeDays(365), "1 year ago");
  assert.equal(relativeDays(2630), "7 years ago");
});

test("age from posted_at, else first_seen_at", () => {
  assert.equal(ageLabel({ posted_at: day(3), first_seen_at: day(1) }, NOW), "Posted 3 days ago");
  assert.equal(ageLabel({ posted_at: null, first_seen_at: day(40) }, NOW), "Seen 5 weeks ago");
  assert.equal(ageLabel({ posted_at: null, first_seen_at: "bad" }, NOW), null);
});

test("old postings", () => {
  assert.equal(isOldPosting({ posted_at: day(31), first_seen_at: day(1) }, NOW), true);
  assert.equal(isOldPosting({ posted_at: day(30), first_seen_at: day(1) }, NOW), false);
  assert.equal(isOldPosting({ posted_at: null, first_seen_at: day(45) }, NOW), true);
  // A recent posting first seen long ago is judged by its posting date.
  assert.equal(isOldPosting({ posted_at: day(2), first_seen_at: day(45) }, NOW), false);
});

test("old posting flag says posted or seen", () => {
  assert.equal(
    oldPostingLabel({ posted_at: day(31), first_seen_at: day(1) }),
    "Posted 30+ days ago, may be closed",
  );
  assert.equal(
    oldPostingLabel({ posted_at: null, first_seen_at: day(45) }),
    "Seen 30+ days ago, may be closed",
  );
});

test("calendar days in India", () => {
  // 23:00 IST on the 15th, read at 01:00 IST on the 16th: two hours, but "yesterday".
  const lateYesterday = Date.parse("2026-12-15T17:30:00Z");
  const earlyToday = Date.parse("2026-12-15T19:30:00Z");
  assert.equal(daysAgo(lateYesterday, earlyToday), 1);
  assert.equal(
    ageLabel({ posted_at: new Date(lateYesterday).toISOString(), first_seen_at: day(9) }, earlyToday),
    "Posted yesterday",
  );
  // 01:00 IST on the 16th is still the 15th in UTC: the deadline day is India's.
  assert.equal(closesSoonLabel("2026-12-16", earlyToday), "Closes today");
  assert.equal(closesSoonLabel("2026-12-15", earlyToday), null);
});

test("new since the last visit", () => {
  assert.equal(isNewSince({ first_seen_at: day(0) }, day(1)), true);
  assert.equal(isNewSince({ first_seen_at: day(2) }, day(1)), false);
  assert.equal(isNewSince({ first_seen_at: day(0) }, null), false);
  // First seen long ago but first scored for me after the visit: new.
  assert.equal(isNewSince({ first_seen_at: day(5), first_scored_at: day(0) }, day(1)), true);
  assert.equal(isNewSince({ first_seen_at: day(5), first_scored_at: null }, day(1)), false);
  assert.equal(newSinceMessage(3), "3 new since your last visit");
});

test("closes soon", () => {
  assert.equal(closesSoonLabel("2026-12-16", NOW), "Closes today");
  assert.equal(closesSoonLabel("2026-12-17", NOW), "Closes tomorrow");
  assert.equal(closesSoonLabel("2026-12-20", NOW), "Closes in 4 days");
  assert.equal(closesSoonLabel("2026-12-31", NOW), null);
  assert.equal(closesSoonLabel("2026-12-01", NOW), null);
  assert.equal(closesSoonLabel(null, NOW), null);
});
