// spec-fresher-polish: the filter click race, the keyword search and the deferred counts.
// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  DEFAULT_FEED_CONTROLS,
  PENDING_CONTROLS_MS,
  applyControlsUpdate,
  cleanQuery,
  controlsFromSearch,
  facetsQuery,
  feedHref,
  feedQuery,
  feedSearch,
  hasActiveFilters,
  latestControls,
  settlePending,
  toggleSource,
  toggleType,
} from "./feed.ts";

test("two quick chip clicks both land: the second builds on the first", () => {
  // /feed?type=internship&src=linkedin: Internship off, then LinkedIn off, 50 ms apart.
  const url = feedSearch({
    ...DEFAULT_FEED_CONTROLS,
    types: ["internship"],
    sources: ["linkedin"],
  });
  let pending = null as { search: string; at: number } | null;
  const click = (update: Parameters<typeof applyControlsUpdate>[1], at: number) => {
    const next = applyControlsUpdate(latestControls(url, pending, at), update);
    pending = { search: feedSearch(next), at };
    return next;
  };
  click((c) => toggleType(c, "internship"), 1000);
  // The URL has not changed yet (the router is still replacing it).
  const second = click((c) => toggleSource(c, "linkedin"), 1050);
  assert.equal(feedHref(second), "/feed");
});

test("the old behaviour lost the first click (the regression the helper prevents)", () => {
  const stale = controlsFromSearch("type=internship&src=linkedin");
  const lost = toggleSource(stale, "linkedin");
  assert.equal(feedHref(lost), "/feed?type=internship");
});

test("the URL wins once it caught up, or once the request is too old", () => {
  const pending = { search: "type=internship", at: 0 };
  assert.deepEqual(latestControls("", pending, 10).types, ["internship"]);
  assert.equal(settlePending("type=internship", pending, 10), null);
  assert.deepEqual(settlePending("", pending, 10), pending);
  assert.deepEqual(latestControls("remote=1", pending, PENDING_CONTROLS_MS).types, []);
  assert.equal(settlePending("remote=1", pending, PENDING_CONTROLS_MS), null);
  assert.deepEqual(latestControls("remote=1", null, 0).remote, true);
});

test("a plain value is applied as it is", () => {
  const next = { ...DEFAULT_FEED_CONTROLS, remote: true };
  assert.equal(applyControlsUpdate(DEFAULT_FEED_CONTROLS, next), next);
});

test("keywords round-trip through the URL and the API query", () => {
  const controls = { ...DEFAULT_FEED_CONTROLS, query: "  React  Native " };
  assert.equal(feedHref(controls), "/feed?q=React++Native");
  assert.equal(controlsFromSearch("q=React%20Native").query, "React Native");
  assert.equal(feedQuery(controls).q, "React  Native");
  assert.equal(hasActiveFilters(controls), true);
  // Fewer than 2 letters or digits: no search.
  assert.equal(cleanQuery("c"), "");
  assert.equal(cleanQuery(" !! "), "");
  assert.equal(cleanQuery("Go"), "Go");
  assert.equal(cleanQuery("x".repeat(150)).length, 100);
  assert.equal(feedQuery({ ...DEFAULT_FEED_CONTROLS, query: "c" }).q, undefined);
});

test("the counts are a second, one-card request for the same filters", () => {
  const controls = { ...DEFAULT_FEED_CONTROLS, types: ["internship" as const], query: "react" };
  const query = facetsQuery(controls);
  assert.equal(query.include_facets, true);
  assert.equal(query.limit, 1);
  assert.equal(query.record_visit, undefined);
  assert.deepEqual(query.job_type, ["internship"]);
  assert.equal(query.q, "react");
});
