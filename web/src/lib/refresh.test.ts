// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  MAX_STATUS_FAILURES,
  NO_STATE,
  REFRESH_BACKOFF_MS,
  REFRESH_POLL_MS,
  REFRESH_SLOWER_POLL_MS,
  REFRESH_SLOW_POLL_MS,
  RequestSequence,
  REFRESH_START_FAILED_MESSAGE,
  SPEND_CAPS_HREF,
  blockInfo,
  doneMessage,
  failureMessage,
  formatCountdown,
  hasSourceLines,
  inFlightPollDelay,
  isInFlight,
  msUntil,
  nextPollDelay,
  planText,
  problemReason,
  progressLabel,
  refusalMessage,
  skipText,
  sourceLine,
  statusFailure,
  trackState,
  usdText,
} from "./refresh.ts";

const MIN = 60_000;
const HOUR = 60 * MIN;

test("in flight: queued, running and ingesting only", () => {
  assert.equal(isInFlight("queued"), true);
  assert.equal(isInFlight("running"), true);
  assert.equal(isInFlight("ingesting"), true);
  for (const state of ["none", "succeeded", "failed", "refused"] as const) {
    assert.equal(isInFlight(state), false, state);
  }
});

test("progress labels per state", () => {
  const base = { added: null, reason: null };
  assert.equal(progressLabel({ ...base, state: "queued" }), "Starting…");
  assert.equal(progressLabel({ ...base, state: "running" }), "Searching LinkedIn…");
  assert.equal(progressLabel({ ...base, state: "ingesting" }), "Adding Listings…");
  assert.equal(progressLabel({ ...base, state: "succeeded", added: 23 }), "Done — 23 Listings collected.");
  assert.equal(
    progressLabel({ ...base, state: "failed", reason: "timed_out" }),
    "Refresh failed: it timed out on Apify.",
  );
  assert.equal(progressLabel({ ...base, state: "none" }), null);
  assert.equal(progressLabel({ ...base, state: "refused" }), null);
});

test("done and failure messages", () => {
  assert.equal(doneMessage(1), "Done — 1 Listing collected.");
  assert.equal(doneMessage(0), "Done — no new Listings this time.");
  assert.equal(doneMessage(null), "Done — no new Listings this time.");
  assert.equal(failureMessage("key_invalid"), "Refresh failed: Apify rejected your token.");
  assert.equal(failureMessage("something_new"), "Refresh failed. Try again later.");
  assert.equal(failureMessage(null), "Refresh failed. Try again later.");
});

test("countdown formatting rounds minutes up", () => {
  assert.equal(formatCountdown(3 * HOUR + 12 * MIN), "3 h 12 m");
  assert.equal(formatCountdown(3 * HOUR + 11 * MIN + 1), "3 h 12 m");
  assert.equal(formatCountdown(4 * HOUR), "4 h 0 m"); // AC2: minutes always shown with hours
  assert.equal(formatCountdown(45 * MIN), "45 m");
  assert.equal(formatCountdown(59 * MIN + 30_000), "1 h 0 m");
  assert.equal(formatCountdown(30_000), "less than a minute");
  assert.equal(formatCountdown(0), "less than a minute");
  assert.equal(formatCountdown(Number.NaN), "less than a minute");
});

test("msUntil", () => {
  const now = Date.parse("2026-12-08T10:00:00Z");
  assert.equal(msUntil("2026-12-08T13:12:00Z", now), 3 * HOUR + 12 * MIN);
  assert.equal(msUntil("2026-12-08T09:00:00Z", now), 0);
  assert.equal(msUntil(null, now), 0);
  assert.equal(msUntil("not a date", now), 0);
});

test("each blocking reason maps to a message and, where useful, a link", () => {
  const now = Date.parse("2026-12-08T10:00:00Z");
  assert.equal(blockInfo(null, null, now), null);
  assert.deepEqual(blockInfo("cooldown", "2026-12-08T13:12:00Z", now), {
    message: "Next refresh in 3 h 12 m",
    action: null,
  });
  assert.deepEqual(blockInfo("no_key", null, now)?.action, {
    label: "Connect Apify",
    href: "/settings/provider-key",
  });
  const consent = blockInfo("no_consent", null, now)?.action?.href ?? "";
  assert.ok(consent.startsWith("/settings/consent?"));
  assert.equal(new URLSearchParams(consent.split("?")[1]).get("next"), "/feed");
  assert.equal(new URLSearchParams(consent.split("?")[1]).get("purpose"), "provider_runs");
  assert.equal(blockInfo("no_preferences", null, now)?.action?.href, "/settings/preferences");
  assert.equal(SPEND_CAPS_HREF, "/settings/provider-key#spend-caps");
  for (const caps of ["run_cap", "monthly_cap"]) {
    assert.equal(blockInfo(caps, null, now)?.action?.href, SPEND_CAPS_HREF, caps);
  }
  assert.equal(blockInfo("platform_cap", null, now)?.action, null);
  assert.equal(blockInfo("in_progress", null, now)?.message, "A collection is running.");
  assert.equal(blockInfo("something_new", null, now)?.message, "A refresh can't start right now.");
});

test("poll delay backs off on errors", () => {
  assert.equal(nextPollDelay(0), REFRESH_POLL_MS);
  assert.deepEqual(
    [1, 2, 3, 4, 5, 9].map(nextPollDelay),
    [3000, 6000, 12000, 30000, 30000, 30000],
  );
  assert.equal(REFRESH_BACKOFF_MS.at(-1), 30000);
});

test("refusal bodies", () => {
  const now = Date.parse("2026-12-08T10:00:00Z");
  assert.equal(problemReason({ reason: "no_key" }), "no_key");
  assert.equal(problemReason({ reason: 3 }), null);
  assert.equal(problemReason(null), null);
  assert.equal(problemReason("x"), null);
  assert.equal(
    refusalMessage({ reason: "cooldown", next_allowed_at: "2026-12-08T12:00:00Z" }, now),
    "Next refresh in 2 h 0 m",
  );
  assert.equal(refusalMessage({ reason: "no_key" }, now), "Connect Apify to collect fresh jobs.");
  assert.equal(refusalMessage({ detail: "?" }, now), REFRESH_START_FAILED_MESSAGE);
});

test("polling slows down while a run stays in one state", () => {
  assert.equal(inFlightPollDelay(0), REFRESH_POLL_MS);
  assert.equal(inFlightPollDelay(59_999), 3000);
  assert.equal(inFlightPollDelay(60_000), REFRESH_SLOW_POLL_MS);
  assert.equal(inFlightPollDelay(5 * MIN - 1), 10_000);
  assert.equal(inFlightPollDelay(5 * MIN), REFRESH_SLOWER_POLL_MS);
  assert.equal(inFlightPollDelay(2 * HOUR), 30_000);
  assert.equal(inFlightPollDelay(Number.NaN), 3000);
});

test("the state clock restarts only when the run or its state changes", () => {
  const a = trackState(NO_STATE, { state: "running", run_id: "r1" }, 1000);
  assert.deepEqual(a, { key: "r1:running", since: 1000 });
  assert.equal(trackState(a, { state: "running", run_id: "r1" }, 90_000), a);
  assert.deepEqual(trackState(a, { state: "ingesting", run_id: "r1" }, 90_000), {
    key: "r1:ingesting",
    since: 90_000,
  });
  assert.deepEqual(trackState(a, { state: "running", run_id: "r2" }, 95_000).since, 95_000);
  // So a run stuck in "running" is polled every 3 s, then 10 s, then 30 s.
  const stuck = trackState(NO_STATE, { state: "running", run_id: "r1" }, 0);
  assert.deepEqual(
    [0, 61_000, 6 * MIN].map((t) =>
      inFlightPollDelay(t - trackState(stuck, { state: "running", run_id: "r1" }, t).since),
    ),
    [3000, 10_000, 30_000],
  );
});

test("failed status reads: signed out stops at once, others give up after 3", () => {
  assert.deepEqual(statusFailure(401, 1), { kind: "signed_out" });
  assert.deepEqual(statusFailure(403, 1), { kind: "signed_out" });
  assert.deepEqual(statusFailure(500, 1), { kind: "retry", delay: 3000 });
  assert.deepEqual(statusFailure(undefined, 2), { kind: "retry", delay: 6000 });
  assert.equal(MAX_STATUS_FAILURES, 3);
  assert.deepEqual(statusFailure(502, 3), { kind: "gave_up" });
  assert.deepEqual(statusFailure(undefined, 7), { kind: "gave_up" });
});

test("only the newest status request's answer is used", () => {
  const seq = new RequestSequence();
  const first = seq.next();
  assert.equal(seq.isLatest(first), true);
  const second = seq.next(); // a later read (or a press of the button)
  assert.equal(seq.isLatest(first), false); // the older answer is dropped
  assert.equal(seq.isLatest(second), true);
  const press = seq.next();
  assert.equal(seq.isLatest(second), false);
  assert.equal(seq.isLatest(press), true);
});

// --------------------------------------------------------------------------- every source

const NOW = Date.parse("2026-12-16T12:00:00Z");
const line = (over: Record<string, unknown>) => ({
  source: "naukri" as const,
  label: "Naukri",
  state: "waiting" as const,
  found: null,
  added: null,
  reason: null,
  ran_at: null,
  next_allowed_at: null,
  ...over,
});

test("source lines: waiting, running, done, failed", () => {
  assert.equal(sourceLine(line({}), NOW), "Naukri: waiting…");
  assert.equal(sourceLine(line({ state: "queued" }), NOW), "Naukri: starting…");
  assert.equal(sourceLine(line({ state: "running" }), NOW), "Naukri: searching…");
  assert.equal(sourceLine(line({ state: "ingesting" }), NOW), "Naukri: adding Listings…");
  assert.equal(sourceLine(line({ state: "succeeded", added: 12 }), NOW), "Naukri: 12 Listings collected");
  assert.equal(sourceLine(line({ state: "succeeded", added: 1 }), NOW), "Naukri: 1 Listing collected");
  assert.equal(sourceLine(line({ state: "succeeded", added: 0 }), NOW), "Naukri: no new Listings");
  assert.equal(
    sourceLine(line({ state: "failed", reason: "timed_out" }), NOW),
    "Naukri failed: it timed out on Apify.",
  );
  assert.equal(sourceLine(line({ state: "failed", reason: "nope" }), NOW), "Naukri failed.");
});

test("a skipped source says why, a cooldown says when it ran", () => {
  const ran = new Date(NOW - 40 * MIN).toISOString();
  assert.equal(
    sourceLine(line({ state: "skipped", reason: "cooldown", ran_at: ran }), NOW),
    "Naukri ran 40 min ago; skipped.",
  );
  assert.equal(skipText(line({ reason: "cooldown" }), NOW), "Naukri ran recently; skipped");
  assert.equal(
    skipText(line({ label: "Wellfound", reason: "monthly_cap" }), NOW),
    "Wellfound skipped: it would pass your monthly spend cap",
  );
  assert.equal(skipText(line({ reason: "weird" }), NOW), "Naukri skipped: it can't run right now");
  assert.equal(
    skipText(line({ reason: "cooldown", ran_at: new Date(NOW - 3 * HOUR).toISOString() }), NOW),
    "Naukri ran 3 h ago; skipped",
  );
});

test("only a refresh of several sources gets a line each", () => {
  assert.equal(hasSourceLines(null), false);
  assert.equal(hasSourceLines({ sources: [line({})] }), false);
  assert.equal(hasSourceLines({ sources: [line({}), line({ source: "wellfound" })] }), true);
});

test("money reads plainly", () => {
  assert.equal(usdText(0), "free");
  assert.equal(usdText(0.2), "$0.20");
  assert.equal(usdText(0.004), "less than $0.01");
});

const planSource = (over: Record<string, unknown>) => ({
  source: "linkedin" as const,
  label: "LinkedIn",
  usd: 0.2,
  up_to: false,
  will_run: true,
  reason: null,
  ran_at: null,
  next_allowed_at: null,
  ...over,
});

test("the plan says what each source adds and the most it could cost", () => {
  const plan = {
    sources: [
      planSource({}),
      planSource({ source: "naukri", label: "Naukri", usd: 0.05, up_to: true }),
      planSource({ source: "unstop", label: "Unstop", usd: 0, up_to: false }),
    ],
    total_usd: 0.25,
    budget_left_usd: 1.5,
  };
  assert.equal(
    planText(plan, NOW),
    "Starts LinkedIn (about $0.20), Naukri (up to $0.05), Unstop (free). About $0.25 in total; $1.50 left this month.",
  );
});

test("with more than one usable key the plan names each key and the pooled budget", () => {
  const plan = {
    sources: [
      planSource({ key_id: "k1", key_label: "Main key" }),
      planSource({ source: "naukri", label: "Naukri", usd: 0.05, up_to: true, key_id: "k2", key_label: "Second" }),
      planSource({ source: "unstop", label: "Unstop", usd: 0, key_id: null, key_label: null }),
    ],
    total_usd: 0.25,
    budget_left_usd: 5.7,
    usable_keys: 2,
  };
  assert.equal(
    planText(plan, NOW),
    "Starts LinkedIn (about $0.20 on Main key), Naukri (up to $0.05 on Second), Unstop (free). About $0.25 in total; $5.70 left across your keys this month.",
  );
  // One usable key reads as before: no key names.
  assert.equal(
    planText({ ...plan, usable_keys: 1 }, NOW),
    "Starts LinkedIn (about $0.20), Naukri (up to $0.05), Unstop (free). About $0.25 in total; $5.70 left this month.",
  );
  assert.equal(
    blockInfo("no_usable_key", null, NOW)?.message,
    "None of your Apify keys can run right now.",
  );
});

test("the plan explains a source that would be skipped, and stays quiet for one that is off", () => {
  const ran = new Date(NOW - 40 * MIN).toISOString();
  const plan = {
    sources: [
      planSource({}),
      planSource({ source: "naukri", label: "Naukri", usd: 0.05, up_to: true, will_run: false, reason: "cooldown", ran_at: ran }),
      planSource({ source: "wellfound", label: "Wellfound", will_run: false, reason: "source_off" }),
    ],
    total_usd: 0.2,
    budget_left_usd: 1,
  };
  assert.equal(
    planText(plan, NOW),
    "Starts LinkedIn (about $0.20). $1.00 left this month. Naukri ran 40 min ago; skipped.",
  );
  assert.equal(planText({ sources: [planSource({ will_run: false, reason: "cooldown" })], total_usd: 0, budget_left_usd: 1 }, NOW), null);
  assert.equal(planText(null, NOW), null);
});

test("a source turned off has its own block message", () => {
  assert.match(blockInfo("source_off", null, NOW)?.message ?? "", /turned off/);
});
