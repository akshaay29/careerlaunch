// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  SETTINGS_JOB_SOURCES_PATH,
  cadenceText,
  HIT_LIMIT_NOTE,
  INDEED_HIT_LIMIT_NOTE,
  INDEED_NOTE,
  onlyNewJobsPaid,
  PARTIAL_READ_NOTE,
  costNote,
  hitLimitNote,
  lastRunLine,
  capNote,
  monthlyEstimate,
  refusalMessage,
  usd,
  withSource,
} from "./personal-sources.ts";

const naukri = {
  source: "naukri",
  label: "Naukri",
  enabled: true,
  paid: true,
  cadence_hours: 12,
  estimated_run_usd: 0.021,
  estimated_monthly_usd: 1.26,
};
const wellfound = { ...naukri, source: "wellfound", label: "Wellfound", cadence_hours: 24, estimated_run_usd: 0.0337, estimated_monthly_usd: 1.01, enabled: false };
const unstop = { ...naukri, source: "unstop", label: "Unstop", paid: false, estimated_run_usd: 0, estimated_monthly_usd: 0 };

test("personal sources: money and cadence read plainly", () => {
  assert.equal(SETTINGS_JOB_SOURCES_PATH, "/settings/job-sources");
  assert.equal(usd(1.26), "$1.26");
  assert.equal(usd(0.004), "under $0.01");
  assert.equal(usd(0), "$0.00");
  assert.equal(cadenceText(12), "every 12 hours");
  assert.equal(cadenceText(24), "once a day");
  assert.equal(cadenceText(48), "every 2 days");
});

test("personal sources: a paid source says it costs money on your key; Unstop is free", () => {
  const paid = costNote(naukri);
  assert.match(paid, /your own Apify key/);
  assert.match(paid, /costs money/);
  assert.match(paid, /at most about \$0\.02 a run/);
  assert.match(paid, /only new jobs are paid for/);
  assert.match(paid, /\$0\.02 a run/);
  assert.match(paid, /\$1\.26 a month/);
  assert.match(costNote(unstop), /^Free/);
  assert.doesNotMatch(costNote(unstop), /costs money/);
});

test("personal sources: the estimate counts only paid sources turned on", () => {
  assert.equal(monthlyEstimate([naukri, wellfound, unstop]), 1.26);
  assert.equal(monthlyEstimate([naukri, { ...wellfound, enabled: true }]), 2.27);
  assert.equal(monthlyEstimate([]), 0);
});

test("personal sources: the estimate is checked against the monthly cap", () => {
  assert.match(capNote(2.27, 4), /monthly spend cap of \$4\.00/);
  assert.match(capNote(2.27, 1), /more than your monthly spend cap of \$1\.00/);
  assert.match(capNote(0, null), /monthly spend cap/);
});

test("personal sources: every refusal reason reads plainly", () => {
  for (const reason of [
    "no_key",
    "no_consent",
    "cooldown",
    "source_disabled",
    "paused",
    "disabled",
    "no_preferences",
  ]) {
    const line = lastRunLine({ last_status: "refused", last_error: reason, last_run_at: null }) ?? "";
    assert.doesNotMatch(line, /did not finish/, reason);
  }
});

test("personal sources: one toggle changes in place", () => {
  const next = { ...wellfound, enabled: true };
  assert.deepEqual(
    withSource([naukri, wellfound, unstop], next).map((s) => s.enabled),
    [true, true, true],
  );
});

test("personal sources: refusals and the last run explain themselves", () => {
  assert.match(refusalMessage("no_key"), /Apify account/);
  assert.match(refusalMessage("no_consent"), /Consent/);
  assert.match(refusalMessage(undefined), /Try again/);
  assert.match(
    lastRunLine({ last_status: "failed", last_error: "charge_below_minimum", last_run_at: null }) ?? "",
    /minimum/,
  );
  assert.equal(lastRunLine({ last_status: null, last_error: null, last_run_at: null }), null);
  assert.equal(
    lastRunLine({ last_status: "succeeded", last_error: null, last_run_at: "2026-12-16T06:30:00Z" }),
    "Last checked 16 Dec, 12:00.",
  );
});

test("personal sources: a run that reached its limit says the next one continues", () => {
  assert.equal(hitLimitNote({ source: "naukri", enabled: true, hit_limit: true }), HIT_LIMIT_NOTE);
  assert.match(HIT_LIMIT_NOTE, /reached its limit; the next run continues with the rest/);
  assert.equal(hitLimitNote({ enabled: true, hit_limit: true }), HIT_LIMIT_NOTE);
  assert.equal(hitLimitNote({ source: "naukri", enabled: true, hit_limit: false }), null);
  assert.equal(hitLimitNote({ source: "naukri", enabled: false, hit_limit: true }), null);
  assert.equal(hitLimitNote({ enabled: true }), null);
});

test("personal sources: a partial Unstop read says jobs may be missing", () => {
  assert.equal(hitLimitNote({ source: "unstop", enabled: true, hit_limit: true }), PARTIAL_READ_NOTE);
  assert.doesNotMatch(PARTIAL_READ_NOTE, /next run continues/);
  assert.equal(hitLimitNote({ source: "unstop", enabled: true, hit_limit: false }), null);
});

test("personal sources: the estimate line says only new jobs are paid for unless Indeed is on", () => {
  const on = { enabled: true, paid: true };
  assert.equal(onlyNewJobsPaid([{ ...on, source: "naukri" }]), true);
  assert.equal(onlyNewJobsPaid([{ ...on, source: "naukri" }, { ...on, source: "indeed" }]), false);
  assert.equal(onlyNewJobsPaid([{ ...on, source: "naukri" }, { enabled: false, paid: true, source: "indeed" }]), true);
});

test("personal sources: Indeed has its own limit and cost wording", () => {
  assert.equal(
    hitLimitNote({ source: "indeed", enabled: true, hit_limit: true }),
    INDEED_HIT_LIMIT_NOTE,
  );
  assert.match(INDEED_HIT_LIMIT_NOTE, /some jobs may be missing/);
  assert.match(INDEED_HIT_LIMIT_NOTE, /300/);
  const indeed = {
    source: "indeed",
    label: "Indeed",
    paid: true,
    estimated_run_usd: 0.011,
    estimated_monthly_usd: 0.33,
    cadence_hours: 24,
  };
  const note = costNote(indeed);
  assert.match(note, /Runs on your own Apify key and costs money/);
  assert.match(note, /about \$0\.33 a month/);
  assert.ok(note.endsWith(INDEED_NOTE));
  // The note must not say both "only new jobs are paid for" and "re-reads the last days".
  assert.doesNotMatch(note, /only new jobs are paid for/);
  assert.match(note, /re-reads the last day or three/);
  assert.match(costNote({ ...indeed, source: "naukri" }), /only new jobs are paid for/);
  assert.match(note, /up to 300/);
  assert.ok(!costNote({ ...indeed, source: "naukri" }).includes(INDEED_NOTE));
});
