// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import type { FeedFacets, FeedLevelFilter } from "../api/types.gen.ts";
import { DEFAULT_FEED_CONTROLS } from "./feed.ts";
import {
  activeFilterCount,
  batchDead,
  experienceCount,
  filtersButtonLabel,
  isDead,
  jobTypeCount,
  sourceGroupCount,
  sourceReason,
  withCount,
} from "./feed-facets.ts";

const FACETS: FeedFacets = {
  total: 20,
  source_kinds: { ats: 12, aggregator: 0, linkedin: 8 },
  job_types: { internship: 7, full_time: 13 },
  experience: { any: 20, fresher: 9, up_to_1: 11, up_to_2: 15, up_to_3: 18 },
  remote: 0,
  stated: 14,
  batch: 20,
  batch_named: 0,
  new: 3,
};

test("counts per control", () => {
  assert.equal(sourceGroupCount(FACETS, "careers"), 12);
  assert.equal(sourceGroupCount(FACETS, "boards"), 0);
  assert.equal(sourceGroupCount(FACETS, "linkedin"), 8);
  assert.equal(sourceGroupCount(null, "linkedin"), null);
  assert.equal(jobTypeCount(FACETS, "internship"), 7);
  assert.equal(experienceCount(FACETS, "0"), 9);
  assert.equal(experienceCount(FACETS, "any"), 20);
  assert.equal(experienceCount(FACETS, "3"), 18);
  assert.equal(withCount("Internship", 7), "Internship (7)");
  assert.equal(withCount("Internship", null), "Internship");
  assert.equal(withCount("Internship", 7, true), "Internship (~7)");
});

test("a control that can match nothing is disabled unless it is on", () => {
  assert.equal(isDead(0, false), true);
  assert.equal(isDead(0, true), false);
  assert.equal(isDead(3, false), false);
  assert.equal(isDead(null, false), false);
  assert.equal(batchDead(FACETS, false), true);
  assert.equal(batchDead(FACETS, true), false);
  assert.equal(batchDead({ ...FACETS, batch_named: 2 }, false), false);
  assert.equal(batchDead(null, false), false);
  assert.equal(sourceReason("boards"), "No jobs from remote job boards in your feed yet");
});

test("the phone's Filters (N) count", () => {
  const level: FeedLevelFilter = {
    experience_max_years: 0,
    hide_unstated_experience: true,
    batch_filter: true,
    batch_year: 2027,
  };
  assert.equal(activeFilterCount(DEFAULT_FEED_CONTROLS, null), 0);
  // Preferences' level filters count (they narrow the feed).
  assert.equal(activeFilterCount(DEFAULT_FEED_CONTROLS, level), 3);
  assert.equal(
    activeFilterCount(
      { ...DEFAULT_FEED_CONTROLS, types: ["internship"], sources: ["careers", "linkedin"], remote: true, newOnly: true, location: "Pune", sort: "newest" },
      null,
    ),
    5,
  );
  // A batch toggle without a graduation year does nothing, so it does not count.
  assert.equal(activeFilterCount({ ...DEFAULT_FEED_CONTROLS, batch: "on" }, null), 0);
  assert.equal(filtersButtonLabel(0), "Filters");
  assert.equal(filtersButtonLabel(3), "Filters (3)");
});
