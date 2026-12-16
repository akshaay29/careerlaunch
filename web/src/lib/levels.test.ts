// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  EXPERIENCE_CHOICES,
  NO_LEVEL_FILTER,
  adjustmentLine,
  batchBadge,
  batchToggleLabel,
  experienceBadge,
  experienceChoice,
  experienceChoiceLabel,
  experienceYears,
  isExperienceChoice,
  levelFilterActive,
  levelTags,
} from "./levels.ts";

test("experience badge reads the range", () => {
  assert.equal(experienceBadge(0, null), "Freshers welcome");
  assert.equal(experienceBadge(0, 0), "Freshers welcome");
  assert.equal(experienceBadge(0, 2), "0–2 yrs");
  assert.equal(experienceBadge(1, 3), "1–3 yrs");
  assert.equal(experienceBadge(2, null), "2+ yrs");
  assert.equal(experienceBadge(1, 1), "1 yr");
  assert.equal(experienceBadge(3, 3), "3 yrs");
  assert.equal(experienceBadge(null, null), null);
  assert.equal(experienceBadge(undefined, undefined), null);
});

test("batch badge collapses consecutive years", () => {
  assert.equal(batchBadge([2025]), "2025 batch");
  assert.equal(batchBadge([2026, 2025]), "2025–26 batch");
  assert.equal(batchBadge([2024, 2025, 2026]), "2024–26 batch");
  assert.equal(batchBadge([2024, 2026]), "2024, 2026 batch");
  assert.equal(batchBadge([2025, 2025]), "2025 batch");
  assert.equal(batchBadge([2099, 2100]), "2099–2100 batch");
  assert.equal(batchBadge([]), null);
  assert.equal(batchBadge(undefined), null);
});

test("level tags: unstated only without an experience badge", () => {
  assert.deepEqual(
    levelTags({ experience_min_years: 0, experience_max_years: 2, eligible_batches: [2026] }),
    { experience: "0–2 yrs", unstated: false, batch: "2026 batch" },
  );
  assert.deepEqual(levelTags({ experience_min_years: null }), {
    experience: null,
    unstated: true,
    batch: null,
  });
});

test("experience choices round-trip with the Preferences bucket", () => {
  assert.deepEqual(
    EXPERIENCE_CHOICES.map((c) => c.label),
    ["Any", "Fresher", "Up to 1 yr", "Up to 2 yrs", "Up to 3 yrs"],
  );
  for (const n of [0, 1, 2, 3]) assert.equal(experienceYears(experienceChoice(n)), n);
  assert.equal(experienceChoice(null), "any");
  assert.equal(experienceChoice(7), "any");
  assert.equal(experienceYears("any"), null);
  assert.equal(experienceChoiceLabel(0), "Fresher");
  assert.equal(experienceChoiceLabel(null), "Any");
  assert.equal(isExperienceChoice("2"), true);
  assert.equal(isExperienceChoice("4"), false);
  assert.equal(isExperienceChoice(2), false);
});

test("level filter is active when it narrows", () => {
  assert.equal(levelFilterActive(NO_LEVEL_FILTER), false);
  assert.equal(levelFilterActive(null), false);
  assert.equal(levelFilterActive({ ...NO_LEVEL_FILTER, experience_max_years: 0 }), true);
  assert.equal(levelFilterActive({ ...NO_LEVEL_FILTER, hide_unstated_experience: true }), true);
  // The batch toggle without a graduation year does nothing.
  assert.equal(levelFilterActive({ ...NO_LEVEL_FILTER, batch_filter: true }), false);
  assert.equal(
    levelFilterActive({ ...NO_LEVEL_FILTER, batch_filter: true, batch_year: 2026 }),
    true,
  );
});

test("batch toggle label needs a graduation year", () => {
  assert.equal(batchToggleLabel(2026), "Only my batch (2026)");
  assert.equal(batchToggleLabel(null), null);
});

test("level-fit lines explain the bonus", () => {
  assert.equal(
    adjustmentLine({
      name: "level_fit",
      points: 10,
      listing_min_years: 0,
      student_max_years: 0,
      inferred: true,
    }),
    "Freshers welcome; you're a fresher (from your graduation year): +10 points",
  );
  assert.equal(
    adjustmentLine({ name: "level_fit", points: 10, listing_min_years: 1, student_max_years: 2 }),
    "Asks for 1+ yrs; you chose up to 2 yrs: +10 points",
  );
  assert.equal(
    adjustmentLine({
      name: "level_fit",
      points: 4,
      listing_min_years: null,
      student_max_years: 0,
      internship: true,
    }),
    "An internship fits your level; you chose fresher: +4 points",
  );
});

test("adjustment lines explain the penalty", () => {
  assert.equal(
    adjustmentLine({
      name: "experience",
      points: -10,
      listing_min_years: 3,
      student_max_years: 1,
    }),
    "Asks for 3+ yrs; you chose up to 1 yr: -10 points",
  );
  assert.equal(
    adjustmentLine({ name: "experience", points: -5, listing_min_years: 1, student_max_years: 0 }),
    "Asks for 1+ yrs; you chose fresher: -5 points",
  );
  assert.equal(
    adjustmentLine({ name: "batch", points: -15, eligible_batches: [2024, 2025], batch_year: 2026 }),
    "Open to the 2024–25 batch only; you graduate in 2026: -15 points",
  );
  assert.equal(
    adjustmentLine({
      name: "batch",
      points: 0,
      info: true,
      eligible_batches: [2025],
      batch_year: 2026,
    }),
    "Open to the 2025 batch only; you graduate in 2026 (no points taken: your batch filter is off)",
  );
});

test("algo 4 penalties explain themselves (spec-fresher-polish)", () => {
  assert.equal(
    adjustmentLine({ name: "seniority", points: -15, title_marker: "Senior", student_max_years: 0 }),
    "“Senior” in the title marks a senior role; your level is fresher: -15 points",
  );
  assert.equal(
    adjustmentLine({ name: "unstated_experience", points: -5, student_max_years: 1 }),
    "The job doesn't say how much experience it wants; you chose up to 1 yr: -5 points",
  );
  assert.equal(
    adjustmentLine({ name: "old_posting", points: -10, age_days: 2630 }),
    "Posted 7 years ago, it may be closed: -10 points",
  );
});
