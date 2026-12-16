// The first-run dashboard tour (Release 4): its steps and pure helpers. The UI is
// components/tour/dashboard-tour.tsx; anchors are `data-tour` attributes on the dashboard and
// in the app shell.

import { DASHBOARD_PATH } from "./auth-paths.ts";

/** localStorage key (versioned: a new tour gets a new key and is shown once again). */
export const TOUR_STORAGE_KEY = "careerlaunch.tour.v1";

/** `/dashboard?tour=1` replays the tour (from another page); the param is removed afterwards. */
export const TOUR_REPLAY_PARAM = "tour";
export const TOUR_REPLAY_HREF = `${DASHBOARD_PATH}?${TOUR_REPLAY_PARAM}=1`;

/** Dispatched on `window` to replay the tour while the dashboard is open. */
export const TOUR_REPLAY_EVENT = "careerlaunch:tour";

export const TOUR_LABEL = "Take the tour";

export type TourStep = {
  id: string;
  title: string;
  body: string;
  /** CSS selectors, best first: the first one with a visible element is the anchor. */
  anchors: readonly string[];
};

const tour = (name: string) => `[data-tour="${name}"]`;

export const TOUR_STEPS: readonly TourStep[] = [
  {
    id: "setup",
    title: "Finish setting up",
    body: "These steps unlock your ranked feed. Each one links to the page where you complete it.",
    anchors: [tour("setup")],
  },
  {
    id: "matches",
    title: "Your top matches",
    body: "Your five best-scoring Listings. Open feed shows them all, with filters and why each one scored what it did.",
    anchors: [tour("top-matches")],
  },
  {
    id: "refresh",
    title: "Refresh now",
    body: "Collect fresh LinkedIn Listings for your Preferences on your own Apify account. New matches show up here and in your feed.",
    anchors: [tour("refresh-now")],
  },
  {
    id: "tracker",
    title: "Your Tracker",
    body: "Save Listings, then move each application through its Status on a board, and keep an eye on deadlines.",
    anchors: [tour("nav-tracker"), tour("nav-menu")],
  },
  {
    id: "settings",
    title: "Connect Apify in Settings",
    body: "Open Settings, then Apify connection, to add your own Apify key and set spend caps. You can replay this tour from this menu.",
    anchors: [tour("account-menu"), tour("nav-menu")],
  },
];

/** spec-fresher-polish: the last step when an Apify key is already connected (it must not
 * say "Connect Apify"). */
export const APIFY_CONNECTED_STEP = {
  title: "Your Apify connection",
  body: "Apify is connected. Open Settings, then Apify connection, to see your usage or change your spend caps. You can replay this tour from this menu.",
} as const;

/** The last step when keys exist but none can run (all off, invalid or out of credit): it
 * must neither say "Connect Apify" nor "Apify is connected". */
export const APIFY_STALLED_STEP = {
  title: "Your Apify keys need attention",
  body: "All your keys are off or out of credit. Open Settings, then Apify connection, to turn one on or add another. You can replay this tour from this menu.",
} as const;

/** `true`/`false` (connected or not) or the three states. */
export type TourApifyState = boolean | "none" | "connected" | "stalled";

/** The tour's steps for this Student: the settings step reads differently once Apify is
 * connected, or when its keys are stalled. */
export function tourSteps(apify: TourApifyState): readonly TourStep[] {
  const copy =
    apify === true || apify === "connected"
      ? APIFY_CONNECTED_STEP
      : apify === "stalled"
        ? APIFY_STALLED_STEP
        : null;
  if (!copy) return TOUR_STEPS;
  return TOUR_STEPS.map((step) => (step.id === "settings" ? { ...step, ...copy } : step));
}

/** A step with the selector that matched when it was last resolved (it keeps its whole
 * `anchors` list, so a breakpoint change can pick another candidate). */
export type ResolvedStep = TourStep & { anchor: string };

type IsAvailable = (selector: string) => boolean;

/** The first candidate with a visible element right now, or null (a throwing check is "no"). */
export function firstAvailableAnchor(
  anchors: readonly string[],
  isAvailable: IsAvailable,
): string | null {
  const found = anchors.find((selector) => {
    try {
      return isAvailable(selector);
    } catch {
      return false;
    }
  });
  return found ?? null;
}

/** The steps that have an anchor right now, each with the selector that matched. A step whose
 * anchors are all missing (or hidden) is skipped. */
export function resolveTourSteps(steps: readonly TourStep[], isAvailable: IsAvailable): ResolvedStep[] {
  const out: ResolvedStep[] = [];
  for (const step of steps) {
    const anchor = firstAvailableAnchor(step.anchors, isAvailable);
    if (anchor !== null) out.push({ ...step, anchor });
  }
  return out;
}

/**
 * The step to show when moving from `from` by `direction` (+1 Next, -1 Back, 0 "this one"),
 * with its anchor re-resolved from its candidates (the layout may have changed since the tour
 * started): the first step that way with a visible candidate. null when none is left (Next:
 * the tour is over; Back: stay where you are).
 */
export function nextAvailableIndex(
  steps: readonly { anchors: readonly string[] }[],
  from: number,
  direction: 1 | -1 | 0,
  isAvailable: IsAvailable,
): { index: number; anchor: string } | null {
  const step = direction === 0 ? 1 : direction;
  for (let i = from + direction; i >= 0 && i < steps.length; i += step) {
    const anchor = firstAvailableAnchor(steps[i].anchors, isAvailable);
    if (anchor !== null) return { index: i, anchor };
  }
  return null;
}

/**
 * After a resize (e.g. a breakpoint swapped the desktop nav for the menu button): the current
 * step with its anchor re-resolved, else the nearest later step, else the nearest earlier one.
 * null when no step has an anchor any more (the popover then stays put as a bottom sheet).
 */
export function reresolveCurrent(
  steps: readonly { anchors: readonly string[] }[],
  index: number,
  isAvailable: IsAvailable,
): { index: number; anchor: string } | null {
  return (
    nextAvailableIndex(steps, index, 0, isAvailable) ??
    nextAvailableIndex(steps, index, -1, isAvailable)
  );
}

/** `steps` with step `index` pointing at `anchor` (the same array when nothing changed). */
export function withStepAnchor<S extends { anchor: string }>(
  steps: readonly S[],
  index: number,
  anchor: string,
): readonly S[] {
  if (steps[index]?.anchor === anchor) return steps;
  return steps.map((s, i) => (i === index ? { ...s, anchor } : s));
}

/** "Step 2 of 5" (index is 0-based). */
export function stepCountText(index: number, total: number): string {
  return `Step ${index + 1} of ${total}`;
}

/** What the step's live region announces: the count, and on the last step that Done ends it
 * (the main button's label changes from Next to Done there). */
export function stepAnnouncement(index: number, total: number): string {
  const count = stepCountText(index, total);
  return index === total - 1 ? `${count}. Last step: Done closes the tour.` : count;
}

// ------------------------------------------------------------------------------ storage

export type TourStatus = "completed" | "skipped";
export type TourRecord = { status: TourStatus; at: string };

/** What the browser remembers: a record, nothing (or junk), or storage that can't be read. */
export type TourMemory =
  | { kind: "seen"; record: TourRecord }
  | { kind: "unseen" }
  | { kind: "unavailable" };

export type StorageLike = Pick<Storage, "getItem" | "setItem">;

/** A stored record, or null for anything else (missing, junk JSON, wrong shape). */
export function parseTourRecord(raw: string | null): TourRecord | null {
  if (raw === null) return null;
  let value: unknown;
  try {
    value = JSON.parse(raw);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) return null;
  const { status, at } = value as { status?: unknown; at?: unknown };
  if (status !== "completed" && status !== "skipped") return null;
  return { status, at: typeof at === "string" ? at : "" };
}

export function readTourMemory(storage: StorageLike | null | undefined): TourMemory {
  if (!storage) return { kind: "unavailable" };
  let raw: string | null;
  try {
    raw = storage.getItem(TOUR_STORAGE_KEY);
  } catch {
    return { kind: "unavailable" };
  }
  const record = parseTourRecord(raw);
  return record ? { kind: "seen", record } : { kind: "unseen" };
}

/** Starts by itself only for a browser that can remember it was shown (blocked storage would
 * otherwise show it on every visit). */
export function shouldAutoStart(memory: TourMemory): boolean {
  return memory.kind === "unseen";
}

/** Remembers how the tour ended; false when storage refused (the tour closes anyway). */
export function writeTourRecord(
  storage: StorageLike | null | undefined,
  status: TourStatus,
  now: Date = new Date(),
): boolean {
  if (!storage) return false;
  try {
    storage.setItem(TOUR_STORAGE_KEY, JSON.stringify({ status, at: now.toISOString() }));
    return true;
  } catch {
    return false;
  }
}

/** What should open the tour once the dashboard has settled: a replay that was asked for
 * (`?tour=1` or "Take the tour"), the first-run auto-start, or nothing. The auto-start needs
 * Preferences that were actually read (`canAutoStart`) and a browser with no record. */
export function tourRequest(input: {
  replay: boolean;
  canAutoStart: boolean;
  memory: TourMemory;
}): "replay" | "auto" | null {
  if (input.replay) return "replay";
  if (input.canAutoStart && shouldAutoStart(input.memory)) return "auto";
  return null;
}

/** Whether a request starts once the cards have settled: a replay always; the auto-start
 * only when no card shows a problem (an error or "session ended"). */
export function startsAfterSettle(request: "replay" | "auto", cardProblem: boolean): boolean {
  return request === "replay" || !cardProblem;
}

/** Whether a URL query asks for a replay (`?tour=…`, any value). */
export function wantsReplay(search: string): boolean {
  try {
    return new URLSearchParams(search).has(TOUR_REPLAY_PARAM);
  } catch {
    return false;
  }
}

// ------------------------------------------------------------------------------ placement

type Box = { top: number; left: number; bottom: number; right: number; width: number; height: number };

/** Anchored next to its element, or a bottom sheet when the element has no box or is outside
 * the viewport (still, after scrolling it into view). */
export function tourPlacement(
  rect: Box | null,
  viewport: { width: number; height: number },
): "anchored" | "sheet" {
  if (rect === null) return "sheet";
  if (rect.width <= 0 && rect.height <= 0) return "sheet";
  if (rect.bottom <= 0 || rect.right <= 0) return "sheet";
  if (rect.top >= viewport.height || rect.left >= viewport.width) return "sheet";
  return "anchored";
}

/**
 * The one placement computation for a step: whether it is anchored or a bottom sheet, and the
 * box the popover is positioned against (the element's own box, or a point at the bottom
 * centre of the viewport for a sheet). The virtual anchor and the popover's width both use it,
 * so they never disagree.
 */
export function tourAnchorBox(
  rect: Box | null,
  viewport: { width: number; height: number },
): { placement: "anchored" | "sheet"; x: number; y: number; width: number; height: number } {
  const placement = tourPlacement(rect, viewport);
  if (placement === "anchored" && rect !== null) {
    return { placement, x: rect.left, y: rect.top, width: rect.width, height: rect.height };
  }
  return { placement: "sheet", x: viewport.width / 2, y: viewport.height - 8, width: 0, height: 0 };
}
