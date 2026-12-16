// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  appliedThisWeekText,
  checklistDisplay,
  checklistProgress,
  greeting,
  hasUnknown,
  needsOnboarding,
  refreshLines,
  relativeDue,
  setupChecklist,
  showChecklist,
  summaryLinks,
  timeAgo,
  topMatchesEmptyMessage,
  topMatchesFeedHref,
  topMatchesNotice,
  NEW_COUNT_MAX_POLLS,
  NEW_JOBS_HREF,
  newJobsText,
  shouldPollNewCount,
} from "./dashboard.ts";
import {
  NOTHING_TO_RANK_MESSAGE,
  PROVISIONAL_MESSAGE,
  SETUP_NEEDED_MESSAGE,
  belowThresholdCount,
} from "./feed.ts";

const READY = { status: "ready" as const, skills: [{ id: "py", label: "Python", source: "extracted" as const }], custom: [] };
const GRANTED = [
  { purpose: "provider_runs" as const, status: "granted" as const },
  { purpose: "pool_contribution" as const, status: "none" as const },
];

test("only a Student whose Preferences were never saved goes back to onboarding", () => {
  assert.equal(needsOnboarding({ saved: false }), true);
  assert.equal(needsOnboarding({ saved: true }), false);
  assert.equal(needsOnboarding(null), false); // a failed read never redirects
});

test("the greeting follows the hour", () => {
  assert.equal(greeting(4), "Good evening");
  assert.equal(greeting(5), "Good morning");
  assert.equal(greeting(11), "Good morning");
  assert.equal(greeting(12), "Good afternoon");
  assert.equal(greeting(17), "Good evening");
  assert.equal(greeting(23), "Good evening");
});

test("a fully set up Student has every item done and no checklist", () => {
  const items = setupChecklist({
    skillProfile: READY,
    preferences: { saved: true },
    consents: GRANTED,
    providerKey: { has_key: true, needs_reentry: false },
  });
  assert.deepEqual(
    items.map((i) => [i.key, i.state, i.optional]),
    [
      ["skills", "done", false],
      ["preferences", "done", false],
      ["consent", "done", false],
      ["apify", "done", true],
    ],
  );
  assert.deepEqual(checklistProgress(items), { done: 3, total: 3, percent: 100 });
  assert.equal(showChecklist(items), false);
});

test("the optional Apify item never keeps the checklist on screen", () => {
  const items = setupChecklist({
    skillProfile: READY,
    preferences: { saved: true },
    consents: GRANTED,
    providerKey: { has_key: false, needs_reentry: false },
  });
  assert.equal(items[3].state, "todo");
  assert.equal(showChecklist(items), false);
});

test("missing required items show the checklist with progress over required items", () => {
  const items = setupChecklist({
    skillProfile: { status: "ready", skills: [], custom: [] }, // no skills yet
    preferences: { saved: true },
    consents: [{ purpose: "provider_runs", status: "outdated" }],
    providerKey: { has_key: true, needs_reentry: true },
  });
  assert.deepEqual(
    items.map((i) => i.state),
    ["todo", "done", "todo", "todo"],
  );
  assert.deepEqual(checklistProgress(items), { done: 1, total: 3, percent: 33 });
  assert.equal(showChecklist(items), true);
});

test("any skill counts whatever the profile's status; no skill is still to do", () => {
  const custom = setupChecklist({ skillProfile: { status: "ready", skills: [], custom: ["Rust"] } });
  assert.equal(custom[0].state, "done");
  // Hand-typed skills without a readable Resume leave the status "none" or "unreadable".
  const handTyped = setupChecklist({ skillProfile: { status: "none", skills: [], custom: ["Go"] } });
  assert.equal(handTyped[0].state, "done");
  for (const status of ["none", "pending", "unreadable", "failed"] as const) {
    const withSkill = setupChecklist({ skillProfile: { ...READY, status } });
    assert.equal(withSkill[0].state, "done", status);
    const empty = setupChecklist({ skillProfile: { status, skills: [], custom: [] } });
    assert.equal(empty[0].state, "todo", status);
  }
});

test("a source that failed to load is unknown, not done", () => {
  const items = setupChecklist({ skillProfile: null, preferences: undefined, consents: null, providerKey: null });
  assert.deepEqual(
    items.map((i) => i.state),
    ["unknown", "unknown", "unknown", "unknown"],
  );
  assert.equal(showChecklist(items), true);
  assert.equal(checklistProgress(items).done, 0);
});

test("the checklist card shows only for a known to-do; unknowns alone get a small retry", () => {
  const done = { skillProfile: READY, preferences: { saved: true }, consents: GRANTED };
  assert.equal(checklistDisplay(setupChecklist({ ...done, providerKey: null })), "hidden");
  // Preferences could not be read, everything else is done: no checklist card.
  const prefsFailed = setupChecklist({ ...done, preferences: null, providerKey: null });
  assert.equal(checklistDisplay(prefsFailed), "retry");
  assert.equal(hasUnknown(prefsFailed), true);
  // A known to-do next to an unknown: the card (with its unknown item and Try again).
  const mixed = setupChecklist({ ...done, preferences: null, consents: [] });
  assert.equal(checklistDisplay(mixed), "card");
  assert.equal(hasUnknown(mixed), true);
  const allDone = setupChecklist({ ...done, providerKey: { has_key: true, needs_reentry: false } });
  assert.equal(hasUnknown(allDone), false);
  assert.equal(checklistDisplay(setupChecklist({})), "retry");
});

test("items link to their settings pages", () => {
  assert.deepEqual(
    setupChecklist({}).map((i) => i.href),
    ["/settings/skills", "/settings/preferences", "/settings/consent", "/settings/provider-key"],
  );
});

test("an empty Top matches card explains why", () => {
  const base = {
    threshold: 60,
    hidden_below_threshold: false,
    hidden_below_threshold_count: 0,
    hidden_below_threshold_capped: false,
  };
  assert.equal(topMatchesEmptyMessage({ ...base, state: "setup_needed" }), SETUP_NEEDED_MESSAGE);
  assert.equal(topMatchesEmptyMessage({ ...base, state: "ready" }), NOTHING_TO_RANK_MESSAGE);
  const hidden = topMatchesEmptyMessage({
    ...base,
    state: "ready",
    hidden_below_threshold: true,
    hidden_below_threshold_count: 4,
  });
  assert.match(hidden, /threshold of 60/);
  assert.match(hidden, /4 Listings are below it/);
  assert.match(hidden, /lower the threshold/);
  const one = topMatchesEmptyMessage({
    ...base,
    state: "ready",
    hidden_below_threshold: true,
    hidden_below_threshold_count: 1,
  });
  assert.match(one, /1 Listing is below it/);
  const capped = topMatchesEmptyMessage({
    ...base,
    state: "provisional",
    hidden_below_threshold: true,
    hidden_below_threshold_count: 60,
    hidden_below_threshold_capped: true,
  });
  assert.match(capped, /60\+ Listings are below it/);
  // The same words as the feed's notice for the same count.
  assert.ok(capped.includes(belowThresholdCount(60, true)));
});

test("Top matches links to the below-threshold feed when everything is below it", () => {
  assert.equal(topMatchesFeedHref({ hidden_below_threshold: true }), "/feed?below=1");
  assert.equal(topMatchesFeedHref({ hidden_below_threshold: false }), "/feed");
});

test("a provisional feed shows the provisional notice on Top matches", () => {
  assert.equal(topMatchesNotice({ state: "provisional" }), PROVISIONAL_MESSAGE);
  assert.equal(topMatchesNotice({ state: "ready" }), null);
  assert.equal(topMatchesNotice({ state: "setup_needed" }), null);
});

test("summary links point at each board column, in the API's order", () => {
  const links = summaryLinks({
    counts: [
      { status: "saved", count: 3 },
      { status: "applied", count: 1 },
    ],
  });
  assert.deepEqual(links, [
    { status: "saved", label: "Saved", count: 3, href: "/tracker?view=board&column=saved" },
    { status: "applied", label: "Applied", count: 1, href: "/tracker?view=board&column=applied" },
  ]);
  assert.equal(appliedThisWeekText(0), "No applications this week");
  assert.equal(appliedThisWeekText(1), "1 application this week");
  assert.equal(appliedThisWeekText(4), "4 applications this week");
});

test("deadlines read as relative days", () => {
  assert.equal(relativeDue(-1), "overdue");
  assert.equal(relativeDue(0), "today");
  assert.equal(relativeDue(1), "tomorrow");
  assert.equal(relativeDue(9), "in 9 days");
});

const NOW = Date.parse("2026-12-08T12:00:00Z");

test("time ago rounds down to minutes, hours, days", () => {
  assert.equal(timeAgo(null, NOW), null);
  assert.equal(timeAgo("nonsense", NOW), null);
  assert.equal(timeAgo("2026-12-08T11:59:30Z", NOW), "just now");
  assert.equal(timeAgo("2026-12-08T13:00:00Z", NOW), "just now"); // clock skew
  assert.equal(timeAgo("2026-12-08T11:48:00Z", NOW), "12 min ago");
  assert.equal(timeAgo("2026-12-08T09:00:00Z", NOW), "3 h ago");
  assert.equal(timeAgo("2026-12-07T10:00:00Z", NOW), "1 day ago");
  assert.equal(timeAgo("2026-12-05T10:00:00Z", NOW), "3 days ago");
});

const STATUS = {
  state: "none" as const,
  trigger: null,
  started_at: null,
  added: null,
  reason: null,
  can_refresh: true,
  blocking_reason: null,
  next_allowed_at: null,
};

test("refresh lines: never run", () => {
  assert.deepEqual(refreshLines(STATUS, NOW), {
    lastRun: "Never",
    result: null,
    next: "You can refresh now.",
  });
});

test("refresh lines: a manual run that succeeded, in cooldown", () => {
  const lines = refreshLines(
    {
      ...STATUS,
      state: "succeeded",
      trigger: "manual",
      started_at: "2026-12-08T10:00:00Z",
      added: 12,
      can_refresh: false,
      blocking_reason: "cooldown",
      next_allowed_at: "2026-12-08T16:00:00Z",
    },
    NOW,
  );
  assert.deepEqual(lines, {
    lastRun: "2 h ago (you started it)",
    result: "Done — 12 Listings collected.",
    next: "Next refresh in 4 h 0 m.",
  });
});

test("refresh lines: a failed scheduled run, and a refusal", () => {
  const failed = refreshLines(
    { ...STATUS, state: "failed", trigger: "scheduled", started_at: "2026-12-07T12:00:00Z", reason: "timed_out" },
    NOW,
  );
  assert.equal(failed.lastRun, "1 day ago (scheduled)");
  assert.equal(failed.result, "Refresh failed: it timed out on Apify.");
  const blocked = refreshLines(
    { ...STATUS, can_refresh: false, blocking_reason: "no_key" },
    NOW,
  );
  assert.equal(blocked.next, "Connect Apify to collect fresh jobs.");
  const running = refreshLines(
    { ...STATUS, state: "running", trigger: "manual", started_at: "2026-12-08T11:59:00Z", can_refresh: false, blocking_reason: "in_progress" },
    NOW,
  );
  assert.equal(running.result, "Searching LinkedIn…");
  assert.equal(running.next, "A collection is running.");
});

test("new-jobs lines: singular, plural, since a visit or a refresh (spec-fresher-polish)", () => {
  assert.equal(newJobsText(1, "visit"), "1 new job since your last visit");
  assert.equal(newJobsText(5, "visit"), "5 new jobs since your last visit");
  assert.equal(newJobsText(1, "refresh"), "1 new job from this refresh");
  assert.equal(newJobsText(0, "refresh"), "0 new jobs from this refresh");
  assert.equal(NEW_JOBS_HREF, "/feed?new=1");
});

test("the refresh count is polled only while scoring, at most NEW_COUNT_MAX_POLLS times", () => {
  assert.equal(shouldPollNewCount(true, 0), true);
  assert.equal(shouldPollNewCount(true, NEW_COUNT_MAX_POLLS - 1), true);
  assert.equal(shouldPollNewCount(true, NEW_COUNT_MAX_POLLS), false);
  assert.equal(shouldPollNewCount(false, 0), false);
});

test("keys that all are off, invalid or out of credit get their own wording", () => {
  const apify = (providerKey: Parameters<typeof setupChecklist>[0]["providerKey"]) =>
    setupChecklist({ providerKey }).find((i) => i.key === "apify");
  const stalled = apify({ has_key: true, needs_reentry: false, usable: false });
  assert.equal(stalled?.state, "todo");
  assert.equal(stalled?.description, "All your keys are off or out of credit. Open Apify connection.");
  assert.equal(stalled?.href, "/settings/provider-key");
  assert.match(apify({ has_key: false, needs_reentry: false, usable: false })?.description ?? "", /^Connect your own/);
  assert.equal(apify({ has_key: true, needs_reentry: false, usable: true })?.state, "done");
  assert.equal(apify({ has_key: true, needs_reentry: false })?.state, "done");
});
