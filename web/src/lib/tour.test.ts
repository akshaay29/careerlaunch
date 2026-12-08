// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  TOUR_REPLAY_HREF,
  TOUR_STEPS,
  TOUR_STORAGE_KEY,
  type StorageLike,
  nextAvailableIndex,
  parseTourRecord,
  readTourMemory,
  resolveTourSteps,
  shouldAutoStart,
  stepCountText,
  tourPlacement,
  wantsReplay,
  writeTourRecord,
} from "./tour.ts";

function memoryStorage(initial: Record<string, string> = {}): StorageLike & { data: Record<string, string> } {
  const data = { ...initial };
  return {
    data,
    getItem: (key) => (key in data ? data[key] : null),
    setItem: (key, value) => {
      data[key] = String(value);
    },
  };
}

const throwing: StorageLike = {
  getItem: () => {
    throw new Error("SecurityError");
  },
  setItem: () => {
    throw new Error("QuotaExceededError");
  },
};

const available = (present: string[]) => (selector: string) => present.includes(selector);

test("the tour has five steps in order, each with at least one anchor", () => {
  assert.deepEqual(
    TOUR_STEPS.map((s) => s.id),
    ["setup", "matches", "refresh", "tracker", "settings"],
  );
  for (const step of TOUR_STEPS) assert.ok(step.anchors.length > 0);
  assert.equal(TOUR_STORAGE_KEY, "careerlaunch.tour.v1");
  assert.equal(TOUR_REPLAY_HREF, "/dashboard?tour=1");
});

test("resolveTourSteps keeps every step when every anchor is there", () => {
  const all = TOUR_STEPS.flatMap((s) => s.anchors);
  const steps = resolveTourSteps(TOUR_STEPS, available(all));
  assert.equal(steps.length, 5);
  assert.equal(steps[3].anchor, '[data-tour="nav-tracker"]');
  assert.equal(steps[4].anchor, '[data-tour="account-menu"]');
});

test("resolveTourSteps skips missing anchors and falls back to the next candidate", () => {
  // A set-up Student on a phone: no checklist, no desktop nav or account menu.
  const steps = resolveTourSteps(
    TOUR_STEPS,
    available(['[data-tour="top-matches"]', '[data-tour="refresh-now"]', '[data-tour="nav-menu"]']),
  );
  assert.deepEqual(
    steps.map((s) => [s.id, s.anchor]),
    [
      ["matches", '[data-tour="top-matches"]'],
      ["refresh", '[data-tour="refresh-now"]'],
      ["tracker", '[data-tour="nav-menu"]'],
      ["settings", '[data-tour="nav-menu"]'],
    ],
  );
});

test("resolveTourSteps gives nothing when no anchor exists, and survives a throwing check", () => {
  assert.deepEqual(resolveTourSteps(TOUR_STEPS, () => false), []);
  assert.deepEqual(
    resolveTourSteps(TOUR_STEPS, () => {
      throw new Error("bad selector");
    }),
    [],
  );
});

test("nextAvailableIndex moves past anchors that vanished, in the direction of travel", () => {
  const steps = [{ anchor: "a" }, { anchor: "b" }, { anchor: "c" }, { anchor: "d" }];
  const present = available(["a", "c", "d"]);
  assert.equal(nextAvailableIndex(steps, 0, 1, present), 2);
  assert.equal(nextAvailableIndex(steps, 2, -1, present), 0);
  assert.equal(nextAvailableIndex(steps, 3, 1, present), null); // past the end: tour over
  assert.equal(nextAvailableIndex(steps, 0, -1, present), null); // before the start
  assert.equal(nextAvailableIndex(steps, 1, 0, present), 2); // the current one vanished
  assert.equal(nextAvailableIndex(steps, 2, 0, present), 2); // still there
  assert.equal(nextAvailableIndex(steps, 0, 1, () => false), null);
});

test("stepCountText", () => {
  assert.equal(stepCountText(1, 5), "Step 2 of 5");
  assert.equal(stepCountText(0, 1), "Step 1 of 1");
});

test("parseTourRecord accepts only a known status", () => {
  assert.deepEqual(parseTourRecord('{"status":"completed","at":"2026-12-08T00:00:00.000Z"}'), {
    status: "completed",
    at: "2026-12-08T00:00:00.000Z",
  });
  assert.deepEqual(parseTourRecord('{"status":"skipped"}'), { status: "skipped", at: "" });
  for (const junk of [null, "", "{oops", "null", "42", '"completed"', "[]", '{"status":"maybe"}']) {
    assert.equal(parseTourRecord(junk), null, String(junk));
  }
});

test("readTourMemory: seen, unseen (missing or junk), unavailable (missing or throwing storage)", () => {
  assert.deepEqual(readTourMemory(memoryStorage()), { kind: "unseen" });
  assert.deepEqual(readTourMemory(memoryStorage({ [TOUR_STORAGE_KEY]: "{oops" })), { kind: "unseen" });
  assert.equal(
    readTourMemory(memoryStorage({ [TOUR_STORAGE_KEY]: '{"status":"skipped","at":"x"}' })).kind,
    "seen",
  );
  assert.deepEqual(readTourMemory(throwing), { kind: "unavailable" });
  assert.deepEqual(readTourMemory(null), { kind: "unavailable" });
  assert.deepEqual(readTourMemory(undefined), { kind: "unavailable" });
});

test("shouldAutoStart only when storage works and has no record", () => {
  assert.equal(shouldAutoStart({ kind: "unseen" }), true);
  assert.equal(shouldAutoStart({ kind: "unavailable" }), false);
  assert.equal(shouldAutoStart({ kind: "seen", record: { status: "completed", at: "" } }), false);
});

test("writeTourRecord stores a readable record and reports refusals", () => {
  const storage = memoryStorage({ [TOUR_STORAGE_KEY]: "{oops" });
  const now = new Date("2026-12-08T10:00:00.000Z");
  assert.equal(writeTourRecord(storage, "completed", now), true);
  assert.deepEqual(readTourMemory(storage), {
    kind: "seen",
    record: { status: "completed", at: "2026-12-08T10:00:00.000Z" },
  });
  assert.equal(writeTourRecord(throwing, "skipped", now), false);
  assert.equal(writeTourRecord(null, "skipped", now), false);
});

test("wantsReplay reads ?tour", () => {
  assert.equal(wantsReplay("?tour=1"), true);
  assert.equal(wantsReplay("?a=b&tour"), true);
  assert.equal(wantsReplay(""), false);
  assert.equal(wantsReplay("?tours=1"), false);
});

test("tourPlacement: anchored when on screen, a sheet when off screen or without a box", () => {
  const viewport = { width: 390, height: 800 };
  const box = (top: number, left: number, width = 100, height = 40) => ({
    top,
    left,
    width,
    height,
    bottom: top + height,
    right: left + width,
  });
  assert.equal(tourPlacement(box(100, 20), viewport), "anchored");
  assert.equal(tourPlacement(box(780, 20), viewport), "anchored"); // partly visible
  assert.equal(tourPlacement(box(900, 20), viewport), "sheet"); // below
  assert.equal(tourPlacement(box(-60, 20), viewport), "sheet"); // above
  assert.equal(tourPlacement(box(100, 500), viewport), "sheet"); // to the right
  assert.equal(tourPlacement(box(100, 20, 0, 0), viewport), "sheet"); // no box
  assert.equal(tourPlacement(null, viewport), "sheet");
});
