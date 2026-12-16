// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  ageLabel,
  closesSoonLabel,
  isNewSince,
  isOldPosting,
  newSinceMessage,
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

test("new since the last visit", () => {
  assert.equal(isNewSince({ first_seen_at: day(0) }, day(1)), true);
  assert.equal(isNewSince({ first_seen_at: day(2) }, day(1)), false);
  assert.equal(isNewSince({ first_seen_at: day(0) }, null), false);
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
