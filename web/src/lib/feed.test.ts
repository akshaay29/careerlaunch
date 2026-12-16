// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import type { FeedItem } from "../api/types.gen.ts";
import {
  BELOW_THRESHOLD_EMPTY_MESSAGE,
  BELOW_THRESHOLD_LABEL,
  DEFAULT_FEED_CONTROLS,
  FEED_PAGE_SIZE,
  FEED_PATH,
  FILTERED_EMPTY_MESSAGE,
  LOCATION_DEBOUNCE_MS,
  NOTHING_TO_RANK_MESSAGE,
  PROVISIONAL_MESSAGE,
  SETUP_NEEDED_MESSAGE,
  SHOW_BELOW_LABEL,
  activeFilterNames,
  appendFeedPage,
  emptyFeedSummary,
  lowerThresholdLabel,
  belowThresholdCount,
  belowFromParam,
  clampThreshold,
  cleanLocation,
  clearFilters,
  controlsFromParams,
  controlsFromSearch,
  feedChanged,
  feedEmptyMessage,
  feedHref,
  feedNotice,
  feedPageQuery,
  feedQuery,
  feedSearch,
  barLevel,
  hasActiveFilters,
  hasLevelOverrides,
  levelsNarrow,
  showAllLevels,
  hiddenNotice,
  isFiltered,
  mergeFeedPages,
  scoreBadge,
  sourceIds,
  toggleSource,
  toggleType,
  QUERY_INVALID_FALLBACK,
  queryProblem,
} from "./feed.ts";

function item(id: string, score = 70, overrides: Partial<FeedItem> = {}): FeedItem {
  return {
    id,
    title: "Backend Intern",
    company: "Acme",
    location: "Remote",
    job_type: "internship",
    posted_at: null,
    deadline: null,
    url: "https://www.linkedin.com/jobs/view/1",
    source: "linkedin",
    source_label: "LinkedIn",
    skills: [],
    first_seen_at: "2026-11-14T00:00:00Z",
    score,
    below_threshold: false,
    ...overrides,
  };
}

test("copy is neutral", () => {
  assert.equal(FEED_PATH, "/feed");
  assert.equal(SHOW_BELOW_LABEL, "Show below my threshold");
  assert.equal(BELOW_THRESHOLD_LABEL, "Below your threshold");
  assert.equal(
    PROVISIONAL_MESSAGE,
    "Scores are being prepared. These are early matches from the newest Listings.",
  );
  assert.equal(
    SETUP_NEEDED_MESSAGE,
    "Add your skills and job preferences to see Listings ranked for you.",
  );
  assert.equal(
    BELOW_THRESHOLD_EMPTY_MESSAGE,
    "No Listings meet your threshold yet. You can show the ones below it.",
  );
  const all = [
    PROVISIONAL_MESSAGE,
    SETUP_NEEDED_MESSAGE,
    BELOW_THRESHOLD_EMPTY_MESSAGE,
    NOTHING_TO_RANK_MESSAGE,
  ].join(" ");
  for (const pressure of [/apply more/i, /hurry/i, /now!/i, /don't miss/i, /urgent/i]) {
    assert.doesNotMatch(all, pressure);
  }
});

test("the toggle lives in below=1", () => {
  assert.equal(belowFromParam("1"), true);
  for (const value of [undefined, null, "", "0", "true", "yes", " 1"]) {
    assert.equal(belowFromParam(value), false, JSON.stringify(value));
  }
  assert.equal(belowFromParam(["1", "0"]), true);
  assert.equal(belowFromParam(["0", "1"]), false);
  assert.equal(feedHref(true), "/feed?below=1");
  assert.equal(feedHref(false), "/feed");
});

test("feedQuery passes the toggle and the cursor", () => {
  assert.deepEqual(feedQuery(false), { limit: FEED_PAGE_SIZE, show_below_threshold: false });
  assert.deepEqual(feedQuery(true, null), { limit: 20, show_below_threshold: true });
  assert.deepEqual(feedQuery(true, "abc"), {
    limit: 20,
    show_below_threshold: true,
    cursor: "abc",
  });
});

test("score badge", () => {
  assert.equal(scoreBadge(72), "72 / 100");
  assert.equal(scoreBadge(0), "0 / 100");
  assert.equal(scoreBadge(100), "100 / 100");
});

test("appendFeedPage appends items and keeps the first page's hidden count", () => {
  const first = {
    items: [item("a", 90)],
    hiddenBelow: true,
    hiddenCount: 7,
    hiddenCapped: true,
    next: "c1" as string | null,
  };
  const page = {
    items: [item("a", 90), item("b", 80)],
    hiddenBelow: false,
    hiddenCount: 0,
    hiddenCapped: false,
    next: null,
  };
  const merged = appendFeedPage(first, page);
  assert.deepEqual(
    merged.items.map((i) => i.id),
    ["a", "b"],
  );
  assert.equal(merged.hiddenCount, 7);
  assert.equal(merged.hiddenCapped, true);
  assert.equal(merged.hiddenBelow, true);
  assert.equal(merged.next, null);
});

test("mergeFeedPages keeps order and drops repeats", () => {
  const merged = mergeFeedPages([item("a", 90), item("b", 80)], [item("b", 80), item("c", 70)]);
  assert.deepEqual(
    merged.map((i) => i.id),
    ["a", "b", "c"],
  );
});

test("notices and empty states", () => {
  assert.equal(feedNotice("provisional"), PROVISIONAL_MESSAGE);
  assert.equal(feedNotice("ready"), null);
  assert.equal(feedNotice("setup_needed"), null);
  assert.equal(feedEmptyMessage("setup_needed", false), SETUP_NEEDED_MESSAGE);
  assert.equal(feedEmptyMessage("setup_needed", true), SETUP_NEEDED_MESSAGE);
  // The toggle is offered only when Listings really are hidden below the threshold.
  assert.equal(feedEmptyMessage("ready", true), BELOW_THRESHOLD_EMPTY_MESSAGE);
  assert.equal(feedEmptyMessage("ready", false), NOTHING_TO_RANK_MESSAGE);
  assert.equal(feedEmptyMessage("provisional", true), BELOW_THRESHOLD_EMPTY_MESSAGE);
  assert.equal(feedEmptyMessage("provisional", false), NOTHING_TO_RANK_MESSAGE);
});

test("a page from a changed feed is not appended", () => {
  const ready = { state: "ready" as const, threshold: 60 };
  assert.equal(feedChanged(ready, { state: "ready", threshold: 60 }), false);
  assert.equal(feedChanged(ready, { state: "ready", threshold: 70 }), true);
  assert.equal(feedChanged(ready, { state: "provisional", threshold: 60 }), true);
});

test("the hidden notice names the count and the threshold", () => {
  assert.equal(hiddenNotice(200, 81), "200 Listings are below your threshold of 81.");
  assert.equal(hiddenNotice(2, 60), "2 Listings are below your threshold of 60.");
  assert.equal(hiddenNotice(1, 60), "1 Listing is below your threshold of 60.");
  // A provisional count that is only a lower bound, and a count for the filters set.
  assert.equal(hiddenNotice(60, 81, { capped: true }), "60+ Listings are below your threshold of 81.");
  assert.equal(
    hiddenNotice(1, 70, { filtered: true }),
    "1 Listing matching your filters is below your threshold of 70.",
  );
  assert.equal(
    hiddenNotice(60, 70, { capped: true, filtered: true }),
    "60+ Listings matching your filters are below your threshold of 70.",
  );
});

test("the below-threshold count reads the same on the feed and the dashboard", () => {
  assert.equal(belowThresholdCount(500), "500 Listings are");
  assert.equal(belowThresholdCount(1), "1 Listing is");
  assert.equal(belowThresholdCount(1, true), "1+ Listings are");
  assert.equal(belowThresholdCount(200, true), "200+ Listings are");
});

test("controls are read from the URL, ignoring unknown values", () => {
  assert.deepEqual(controlsFromParams({}), DEFAULT_FEED_CONTROLS);
  assert.deepEqual(
    controlsFromParams({ type: "internship", remote: "1", sort: "newest", below: "1", loc: " Pune " }),
    {
      types: ["internship"],
      sources: [],
      remote: true,
      location: "Pune",
      sort: "newest",
      showBelow: true,
      experience: null,
      unstated: null,
      batch: null,
      newOnly: false,
      query: "",
    },
  );
  assert.equal(controlsFromParams({ new: "1" }).newOnly, true);
  assert.equal(controlsFromParams({ new: "yes" }).newOnly, false);
  assert.deepEqual(
    controlsFromParams({ type: ["full_time", "x", "internship", "full_time"] }).types,
    ["internship", "full_time"],
  );
  const odd = controlsFromParams({ remote: "true", sort: "oldest", below: "yes", type: "" });
  assert.deepEqual(odd, DEFAULT_FEED_CONTROLS);
  assert.equal(controlsFromParams({ loc: ["a", "b"] }).location, "a");
  assert.equal(controlsFromParams({ loc: "x".repeat(150) }).location.length, 100);
  assert.equal(cleanLocation("  "), "");
});

test("cleanLocation drops control characters the API rejects", () => {
  assert.equal(cleanLocation("Pune\u0000"), "Pune");
  assert.equal(cleanLocation("\u0007Bengaluru‮"), "Bengaluru");
  assert.equal(cleanLocation("New\tDelhi\n"), "New Delhi");
  assert.equal(cleanLocation("\u0000 \u0000"), "");
  // The joiners Indic scripts need stay.
  assert.equal(cleanLocation("क्‍ष"), "क्‍ष");
  assert.equal(controlsFromParams({ loc: "Pune\u0000" }).location, "Pune");
});

test("the URL round-trips and leaves defaults out", () => {
  assert.equal(feedSearch(DEFAULT_FEED_CONTROLS), "");
  assert.equal(feedHref(DEFAULT_FEED_CONTROLS), "/feed");
  const controls = {
    types: ["internship" as const],
    sources: [],
    remote: true,
    location: "Bengaluru",
    sort: "newest" as const,
    showBelow: false,
    experience: null,
    unstated: null,
    batch: null,
    newOnly: false,
    query: "",
  };
  assert.equal(feedHref({ ...DEFAULT_FEED_CONTROLS, newOnly: true }), "/feed?new=1");
  const href = feedHref(controls);
  assert.equal(href, "/feed?type=internship&remote=1&loc=Bengaluru&sort=newest");
  const params = new URLSearchParams(href.split("?")[1]);
  assert.deepEqual(
    controlsFromParams({
      type: params.getAll("type"),
      remote: params.get("remote"),
      loc: params.get("loc"),
      sort: params.get("sort"),
      below: params.get("below"),
    }),
    controls,
  );
  assert.equal(feedHref({ ...DEFAULT_FEED_CONTROLS, location: "a&b=c" }), "/feed?loc=a%26b%3Dc");
  assert.deepEqual(controlsFromSearch(feedSearch(controls)), controls);
  assert.deepEqual(controlsFromSearch("type=full_time&type=internship&below=1").types, [
    "internship",
    "full_time",
  ]);
  assert.deepEqual(controlsFromSearch(""), DEFAULT_FEED_CONTROLS);
});

test("feedQuery sends only the filters that are set", () => {
  assert.deepEqual(
    feedQuery({
      types: ["internship", "full_time"],
      sources: [],
      remote: true,
      location: " bengaluru ",
      sort: "newest",
      showBelow: true,
      experience: null,
      unstated: null,
      batch: null,
      newOnly: true,
      query: "",
    }, "cur"),
    {
      limit: 20,
      show_below_threshold: true,
      job_type: ["internship", "full_time"],
      location: "bengaluru",
      remote: true,
      sort: "newest",
      new_only: true,
      cursor: "cur",
    },
  );
  assert.deepEqual(feedQuery({ ...DEFAULT_FEED_CONTROLS, location: "   " }), {
    limit: 20,
    show_below_threshold: false,
  });
  // The feed page's first page asks for counts, and records the visit only when told (the
  // first fetch of a page load); later pages do neither.
  assert.deepEqual(feedPageQuery(DEFAULT_FEED_CONTROLS), {
    limit: 20,
    show_below_threshold: false,
    include_facets: true,
  });
  assert.deepEqual(feedPageQuery(DEFAULT_FEED_CONTROLS, null, { recordVisit: true, facets: false }), {
    limit: 20,
    show_below_threshold: false,
    record_visit: true,
  });
  assert.deepEqual(feedPageQuery(DEFAULT_FEED_CONTROLS, "cur", { recordVisit: true }), {
    limit: 20,
    show_below_threshold: false,
    cursor: "cur",
  });
  assert.deepEqual(feedPageQuery(DEFAULT_FEED_CONTROLS, "cur"), {
    limit: 20,
    show_below_threshold: false,
    cursor: "cur",
  });
});

test("filters: chips, clear and active", () => {
  assert.equal(hasActiveFilters(DEFAULT_FEED_CONTROLS), false);
  assert.equal(hasActiveFilters({ ...DEFAULT_FEED_CONTROLS, showBelow: true }), false);
  assert.equal(hasActiveFilters({ ...DEFAULT_FEED_CONTROLS, sort: "newest" }), true);
  assert.equal(hasActiveFilters({ ...DEFAULT_FEED_CONTROLS, remote: true }), true);
  assert.equal(hasActiveFilters({ ...DEFAULT_FEED_CONTROLS, location: "x" }), true);
  const on = toggleType(toggleType(DEFAULT_FEED_CONTROLS, "full_time"), "internship");
  assert.deepEqual(on.types, ["internship", "full_time"]);
  assert.deepEqual(toggleType(on, "internship").types, ["full_time"]);
  const busy = {
    types: on.types,
    sources: ["careers" as const],
    remote: true,
    location: "Pune",
    sort: "newest" as const,
    showBelow: true,
    experience: "0" as const,
    unstated: "hide" as const,
    batch: "on" as const,
    newOnly: true,
    query: "",
  };
  assert.deepEqual(clearFilters(busy), { ...DEFAULT_FEED_CONTROLS, showBelow: true });
  assert.equal(hasActiveFilters({ ...DEFAULT_FEED_CONTROLS, newOnly: true }), true);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, newOnly: true }), true);
  assert.equal(LOCATION_DEBOUNCE_MS, 400);
});

test("only job type, remote and location filter the feed; the sort alone does not", () => {
  assert.equal(isFiltered(DEFAULT_FEED_CONTROLS), false);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, sort: "newest" }), false);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, showBelow: true }), false);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, types: ["internship"] }), true);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, remote: true }), true);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, location: "Pune" }), true);
  assert.equal(isFiltered({ ...DEFAULT_FEED_CONTROLS, location: "  " }), false);
  // Sorted by newest with nothing to rank: not "No Listings match these filters".
  const newest = { ...DEFAULT_FEED_CONTROLS, sort: "newest" as const };
  assert.equal(hasActiveFilters(newest), true); // Clear filters is still offered
  assert.equal(feedEmptyMessage("ready", false, isFiltered(newest)), NOTHING_TO_RANK_MESSAGE);
});

test("an empty filtered feed says so, unless Listings are hidden below the threshold", () => {
  assert.equal(feedEmptyMessage("ready", false, true), FILTERED_EMPTY_MESSAGE);
  assert.equal(feedEmptyMessage("provisional", false, true), FILTERED_EMPTY_MESSAGE);
  assert.equal(feedEmptyMessage("ready", true, true), BELOW_THRESHOLD_EMPTY_MESSAGE);
  assert.equal(feedEmptyMessage("setup_needed", false, true), SETUP_NEEDED_MESSAGE);
});

test("clampThreshold keeps a whole number from 0 to 100", () => {
  assert.equal(clampThreshold(50), 50);
  assert.equal(clampThreshold(-5), 0);
  assert.equal(clampThreshold(105), 100);
  assert.equal(clampThreshold(52.4), 52);
  assert.equal(clampThreshold(Number.NaN), 0);
});

test("source chips: URL param src, API source ids, active filter", () => {
  const careers = toggleSource(DEFAULT_FEED_CONTROLS, "careers");
  const both = toggleSource(toggleSource(DEFAULT_FEED_CONTROLS, "linkedin"), "careers");
  assert.deepEqual(both.sources, ["careers", "linkedin"]); // fixed chip order
  assert.deepEqual(toggleSource(both, "careers").sources, ["linkedin"]);
  assert.equal(feedHref(both), "/feed?src=careers&src=linkedin");
  assert.deepEqual(controlsFromSearch("src=boards&src=nope&src=boards").sources, ["boards"]);
  assert.deepEqual(controlsFromSearch(feedSearch(both)), both);
  assert.equal(isFiltered(careers), true);
  assert.equal(hasActiveFilters(careers), true);
  assert.deepEqual(sourceIds(["boards"]), ["remoteok", "himalayas", "jobicy"]);
  assert.deepEqual(sourceIds(["linkedin", "careers"]), [
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
    "linkedin",
  ]);
  assert.deepEqual(feedQuery(careers).source, [
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
  ]);
  assert.equal("source" in feedQuery(DEFAULT_FEED_CONTROLS), false);
  // Every chip selected is no filter at all.
  const all = controlsFromSearch("src=careers&src=boards&src=linkedin");
  assert.equal(all.sources.length, 3);
  assert.equal("source" in feedQuery(all), false);
  assert.deepEqual(clearFilters(both).sources, []);
});

test("level overrides live in the URL and only overrides are sent", () => {
  const controls = controlsFromSearch("exp=0&unstated=hide&batch=off");
  assert.equal(controls.experience, "0");
  assert.equal(controls.unstated, "hide");
  assert.equal(controls.batch, "off");
  assert.equal(feedSearch(controls), "exp=0&unstated=hide&batch=off");
  assert.deepEqual(feedQuery(controls), {
    limit: 20,
    show_below_threshold: false,
    experience: "0",
    hide_unstated_experience: true,
    batch_filter: false,
  });
  assert.equal(controlsFromSearch("exp=any").experience, "any");
  assert.equal(feedQuery(controlsFromSearch("exp=any")).experience, "any");
  // Invalid values fall back to the Preferences (nothing sent).
  const odd = controlsFromSearch("exp=5&unstated=1&batch=yes");
  assert.deepEqual(odd, DEFAULT_FEED_CONTROLS);
  assert.deepEqual(feedQuery(odd), { limit: 20, show_below_threshold: false });
  assert.equal(hasLevelOverrides(odd), false);
  assert.equal(hasLevelOverrides(controls), true);
  assert.equal(hasActiveFilters(controls), true);
  assert.deepEqual(clearFilters(controls), DEFAULT_FEED_CONTROLS);
});

test("the bar shows overrides first, then the level the API applied", () => {
  const applied = {
    experience_max_years: 1,
    hide_unstated_experience: true,
    batch_filter: true,
    batch_year: 2026,
  };
  assert.deepEqual(barLevel(DEFAULT_FEED_CONTROLS, applied), {
    experience: "1",
    hideUnstated: true,
    batch: true,
    batchYear: 2026,
  });
  assert.deepEqual(
    barLevel({ ...DEFAULT_FEED_CONTROLS, experience: "any", unstated: "show", batch: "off" }, applied),
    { experience: "any", hideUnstated: false, batch: false, batchYear: 2026 },
  );
  assert.deepEqual(barLevel(DEFAULT_FEED_CONTROLS, null), {
    experience: "any",
    hideUnstated: false,
    batch: false,
    batchYear: null,
  });
});

test("Show all levels turns every level filter off in the URL", () => {
  const applied = {
    experience_max_years: 0,
    hide_unstated_experience: true,
    batch_filter: true,
    batch_year: 2026,
  };
  assert.equal(levelsNarrow(DEFAULT_FEED_CONTROLS, applied), true);
  const all = showAllLevels(DEFAULT_FEED_CONTROLS);
  assert.equal(levelsNarrow(all, applied), false);
  const search = new URLSearchParams(feedSearch(all));
  assert.deepEqual(
    [search.get("exp"), search.get("unstated"), search.get("batch")],
    ["any", "show", "off"],
  );
  // Nothing narrows: no button.
  assert.equal(levelsNarrow(DEFAULT_FEED_CONTROLS, null), false);
  // The batch toggle without a graduation year narrows nothing.
  assert.equal(
    levelsNarrow({ ...DEFAULT_FEED_CONTROLS, batch: "on" }, { ...applied, batch_year: null,
      experience_max_years: null, hide_unstated_experience: false }),
    false,
  );
});

test("the applied level filters count as filters for the empty message", () => {
  const level = {
    experience_max_years: 0,
    hide_unstated_experience: false,
    batch_filter: false,
    batch_year: null,
  };
  assert.equal(isFiltered(DEFAULT_FEED_CONTROLS, level), true);
  assert.equal(isFiltered(DEFAULT_FEED_CONTROLS, { ...level, experience_max_years: null }), false);
});

test("an empty feed names the filters that emptied it and the threshold", () => {
  const applied = {
    experience_max_years: 0,
    hide_unstated_experience: true,
    batch_filter: true,
    batch_year: 2027,
  };
  const controls = {
    ...DEFAULT_FEED_CONTROLS,
    types: ["internship" as const],
    location: "  pune ",
    remote: true,
  };
  assert.deepEqual(activeFilterNames(controls, applied), [
    "Internship",
    "Remote",
    "“pune”",
    "Fresher",
    "Hide jobs that don't state experience",
    "Only my batch (2027)",
  ]);
  const summary = emptyFeedSummary(controls, applied, {
    threshold: 70,
    hiddenBelow: true,
    state: "ready",
  });
  assert.equal(
    summary.message,
    "No jobs match Internship + Remote + “pune” + Fresher + Hide jobs that don't state experience + Only my batch (2027) at your threshold of 70.",
  );
  assert.deepEqual(
    { ...summary, message: undefined },
    {
      message: undefined,
      showAllLevels: true,
      clearFilters: true,
      showBelow: true,
      lowerThreshold: true,
    },
  );
  assert.equal(lowerThresholdLabel(70), "Lower your threshold (70)");
});

test("the empty-state buttons appear only when they change something", () => {
  // Levels only, from Preferences: no URL filter to clear; nothing hidden below.
  const applied = {
    experience_max_years: 1,
    hide_unstated_experience: false,
    batch_filter: false,
    batch_year: 2027,
  };
  const levels = emptyFeedSummary(DEFAULT_FEED_CONTROLS, applied, {
    threshold: 60,
    hiddenBelow: false,
    state: "ready",
  });
  assert.equal(levels.message, "No jobs match Up to 1 yr at your threshold of 60.");
  assert.equal(levels.showAllLevels, true);
  assert.equal(levels.clearFilters, false);
  assert.equal(levels.showBelow, false);
  // Nothing hidden below the threshold: lowering it would show nothing more.
  assert.equal(levels.lowerThreshold, false);

  // Only the sort is set: nothing to clear that narrows.
  const sorted = emptyFeedSummary({ ...DEFAULT_FEED_CONTROLS, sort: "newest" }, null, {
    threshold: 60,
    hiddenBelow: true,
    state: "ready",
  });
  assert.equal(sorted.clearFilters, false);
  // A level override set on this page is cleared by Clear filters.
  const override = emptyFeedSummary({ ...DEFAULT_FEED_CONTROLS, experience: "0" }, null, {
    threshold: 60,
    hiddenBelow: false,
    state: "ready",
  });
  assert.equal(override.clearFilters, true);

  // The toggle is on: the threshold hides nothing, so it is neither named nor offered.
  const below = emptyFeedSummary(
    { ...DEFAULT_FEED_CONTROLS, showBelow: true, types: ["full_time"] },
    null,
    { threshold: 60, hiddenBelow: true, state: "ready" },
  );
  assert.equal(below.message, "No jobs match Full-time.");
  assert.equal(below.showBelow, false);
  assert.equal(below.lowerThreshold, false);
  assert.equal(below.showAllLevels, false);

  // No filters: the plain messages stay.
  const none = emptyFeedSummary(DEFAULT_FEED_CONTROLS, null, {
    threshold: 0,
    hiddenBelow: false,
    state: "ready",
  });
  assert.equal(none.message, NOTHING_TO_RANK_MESSAGE);
  assert.equal(none.lowerThreshold, false);
  const hidden = emptyFeedSummary(DEFAULT_FEED_CONTROLS, null, {
    threshold: 80,
    hiddenBelow: true,
    state: "provisional",
  });
  assert.equal(hidden.message, BELOW_THRESHOLD_EMPTY_MESSAGE);
  assert.equal(hidden.showBelow, true);
  assert.equal(hidden.lowerThreshold, true);
});

test("queryProblem reads the API's message for the keywords only", () => {
  const problem = {
    errors: [
      { loc: ["query", "location"], msg: "Bad location." },
      { loc: ["query", "q"], msg: " Enter at least 2 letters or digits. " },
    ],
  };
  assert.equal(queryProblem(problem), "Enter at least 2 letters or digits.");
  assert.equal(queryProblem({ errors: [{ loc: ["query", "q"], msg: "" }] }), QUERY_INVALID_FALLBACK);
  assert.equal(queryProblem({ errors: [{ loc: ["query", "location"], msg: "x" }] }), null);
  assert.equal(queryProblem({ detail: "nope" }), null);
  assert.equal(queryProblem(null), null);
});
