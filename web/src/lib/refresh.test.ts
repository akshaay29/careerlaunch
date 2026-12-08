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
  inFlightPollDelay,
  isInFlight,
  msUntil,
  nextPollDelay,
  problemReason,
  progressLabel,
  refusalMessage,
  statusFailure,
  trackState,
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
