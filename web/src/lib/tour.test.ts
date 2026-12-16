// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  TOUR_REPLAY_HREF,
  TOUR_STEPS,
  tourSteps,
  TOUR_STORAGE_KEY,
  type StorageLike,
  firstAvailableAnchor,
  nextAvailableIndex,
  parseTourRecord,
  readTourMemory,
  reresolveCurrent,
  resolveTourSteps,
  shouldAutoStart,
  startsAfterSettle,
  stepAnnouncement,
  stepCountText,
  tourAnchorBox,
  tourPlacement,
  tourRequest,
  wantsReplay,
  withStepAnchor,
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
  const steps = [{ anchors: ["a"] }, { anchors: ["b"] }, { anchors: ["c"] }, { anchors: ["d"] }];
  const present = available(["a", "c", "d"]);
  assert.deepEqual(nextAvailableIndex(steps, 0, 1, present), { index: 2, anchor: "c" });
  assert.deepEqual(nextAvailableIndex(steps, 2, -1, present), { index: 0, anchor: "a" });
  assert.equal(nextAvailableIndex(steps, 3, 1, present), null); // past the end: tour over
  assert.equal(nextAvailableIndex(steps, 0, -1, present), null); // before the start
  assert.deepEqual(nextAvailableIndex(steps, 1, 0, present), { index: 2, anchor: "c" }); // vanished
  assert.deepEqual(nextAvailableIndex(steps, 2, 0, present), { index: 2, anchor: "c" }); // still there
  assert.equal(nextAvailableIndex(steps, 0, 1, () => false), null);
});

test("nextAvailableIndex re-resolves each step's candidates (a breakpoint change mid-tour)", () => {
  const steps = resolveTourSteps(TOUR_STEPS, available(TOUR_STEPS.flatMap((s) => s.anchors)));
  // Started on a desktop (Tracker nav link), now a phone: only the menu button is left.
  const phone = available(['[data-tour="nav-menu"]']);
  assert.deepEqual(nextAvailableIndex(steps, 2, 1, phone), { index: 3, anchor: '[data-tour="nav-menu"]' });
  // And back to a desktop: the better candidate wins again.
  const desktop = available(['[data-tour="nav-tracker"]', '[data-tour="account-menu"]']);
  assert.deepEqual(nextAvailableIndex(steps, 4, -1, desktop), {
    index: 3,
    anchor: '[data-tour="nav-tracker"]',
  });
});

test("firstAvailableAnchor: best visible candidate, null when none, a throwing check is no", () => {
  assert.equal(firstAvailableAnchor(["a", "b"], available(["a", "b"])), "a");
  assert.equal(firstAvailableAnchor(["a", "b"], available(["b"])), "b");
  assert.equal(firstAvailableAnchor(["a", "b"], available([])), null);
  assert.equal(
    firstAvailableAnchor(["bad", "b"], (sel) => {
      if (sel === "bad") throw new Error("bad selector");
      return true;
    }),
    "b",
  );
});

test("reresolveCurrent: this step's new anchor, else the next one, else an earlier one", () => {
  const steps = [{ anchors: ["a"] }, { anchors: ["b1", "b2"] }, { anchors: ["c"] }];
  assert.deepEqual(reresolveCurrent(steps, 1, available(["b2", "c"])), { index: 1, anchor: "b2" });
  assert.deepEqual(reresolveCurrent(steps, 1, available(["a", "c"])), { index: 2, anchor: "c" });
  assert.deepEqual(reresolveCurrent(steps, 2, available(["a"])), { index: 0, anchor: "a" });
  assert.equal(reresolveCurrent(steps, 1, available([])), null);
});

test("withStepAnchor swaps one step's anchor, and keeps the array when nothing changed", () => {
  const steps = [
    { id: "x", anchor: "a" },
    { id: "y", anchor: "b" },
  ];
  assert.equal(withStepAnchor(steps, 1, "b"), steps);
  const next = withStepAnchor(steps, 1, "c");
  assert.notEqual(next, steps);
  assert.deepEqual(next, [
    { id: "x", anchor: "a" },
    { id: "y", anchor: "c" },
  ]);
  assert.equal(next[0], steps[0]);
});

test("stepCountText", () => {
  assert.equal(stepCountText(1, 5), "Step 2 of 5");
  assert.equal(stepCountText(0, 1), "Step 1 of 1");
});

test("stepAnnouncement says when the last step's button becomes Done", () => {
  assert.equal(stepAnnouncement(1, 5), "Step 2 of 5");
  assert.equal(stepAnnouncement(4, 5), "Step 5 of 5. Last step: Done closes the tour.");
  assert.equal(stepAnnouncement(0, 1), "Step 1 of 1. Last step: Done closes the tour.");
});

test("tourRequest: a replay always; the auto-start only with Preferences read and no record", () => {
  const unseen = { kind: "unseen" } as const;
  const seen = { kind: "seen", record: { status: "skipped", at: "" } } as const;
  assert.equal(tourRequest({ replay: true, canAutoStart: false, memory: seen }), "replay");
  assert.equal(tourRequest({ replay: false, canAutoStart: true, memory: unseen }), "auto");
  assert.equal(tourRequest({ replay: false, canAutoStart: false, memory: unseen }), null);
  assert.equal(tourRequest({ replay: false, canAutoStart: true, memory: seen }), null);
  assert.equal(tourRequest({ replay: false, canAutoStart: true, memory: { kind: "unavailable" } }), null);
});

test("startsAfterSettle: an auto-start waits out a card in trouble; a replay does not", () => {
  assert.equal(startsAfterSettle("auto", false), true);
  assert.equal(startsAfterSettle("auto", true), false);
  assert.equal(startsAfterSettle("replay", true), true);
  assert.equal(startsAfterSettle("replay", false), true);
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

test("tourAnchorBox: the element's box when anchored, a bottom-centre point for a sheet", () => {
  const viewport = { width: 400, height: 800 };
  const rect = { top: 100, left: 20, width: 120, height: 40, bottom: 140, right: 140 };
  assert.deepEqual(tourAnchorBox(rect, viewport), {
    placement: "anchored",
    x: 20,
    y: 100,
    width: 120,
    height: 40,
  });
  const sheet = { placement: "sheet", x: 200, y: 792, width: 0, height: 0 };
  assert.deepEqual(tourAnchorBox({ ...rect, top: 900, bottom: 940 }, viewport), sheet);
  assert.deepEqual(tourAnchorBox({ ...rect, width: 0, height: 0 }, viewport), sheet);
  assert.deepEqual(tourAnchorBox(null, viewport), sheet);
  // The placement always agrees with tourPlacement.
  for (const top of [-100, 0, 400, 799, 800, 1200]) {
    const r = { ...rect, top, bottom: top + 40 };
    assert.equal(tourAnchorBox(r, viewport).placement, tourPlacement(r, viewport));
  }
});

// Every anchor the tour points at must exist in the components, so a renamed `data-tour` (or
// `tour` prop) fails here instead of silently dropping a step.
const ANCHOR_SOURCES = [
  "../components/app-shell/app-shell.tsx",
  "../components/dashboard/dashboard-card.tsx",
  "../components/dashboard/setup-checklist-card.tsx",
  "../components/dashboard/top-matches-card.tsx",
  "../components/feed/refresh-button.tsx",
];

test("every TOUR_STEPS anchor is a data-tour value in the component sources", () => {
  const source = ANCHOR_SOURCES.map((path) => readFileSync(new URL(path, import.meta.url), "utf8")).join("\n");
  // DashboardCard turns its `tour` prop into the attribute.
  assert.match(source, /data-tour=\{tour\}/);
  const names = new Set(
    TOUR_STEPS.flatMap((step) =>
      step.anchors.map((selector) => {
        const match = /^\[data-tour="([^"]+)"\]$/.exec(selector);
        assert.ok(match, `unexpected anchor selector ${selector}`);
        return match[1];
      }),
    ),
  );
  assert.ok(names.size >= 6);
  for (const name of names) {
    const attr = new RegExp(`(?:data-tour|\\btour)=(?:"${name}"|\\{[^}]*"${name}"[^}]*\\})`);
    assert.match(source, attr, `no data-tour="${name}" in the components`);
  }
});

test("the last step does not ask to connect Apify when it is connected (spec-fresher-polish)", () => {
  const off = tourSteps(false).find((s) => s.id === "settings");
  const on = tourSteps(true).find((s) => s.id === "settings");
  assert.match(off?.title ?? "", /Connect Apify/);
  assert.equal(on?.title, "Your Apify connection");
  assert.doesNotMatch(on?.body ?? "", /add your own Apify key/);
  assert.deepEqual(on?.anchors, off?.anchors);
  assert.equal(tourSteps(true).length, TOUR_STEPS.length);
});

test("the tour's last step for keys that are all off or out of credit", () => {
  const stalled = tourSteps("stalled").find((s) => s.id === "settings");
  assert.equal(stalled?.title, "Your Apify keys need attention");
  assert.match(stalled?.body ?? "", /off or out of credit/);
  assert.doesNotMatch(stalled?.title ?? "", /Connect Apify/);
  assert.equal(tourSteps("none").find((s) => s.id === "settings")?.title, tourSteps(false).find((s) => s.id === "settings")?.title);
  assert.equal(tourSteps("connected").find((s) => s.id === "settings")?.title, "Your Apify connection");
});
