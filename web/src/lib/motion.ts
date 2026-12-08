// Shared motion tokens and pure helpers (Release 4). The CSS side lives in globals.css
// (`--duration-*`, `--ease-standard`, `animate-*`, `card-lift`); keep the numbers in step.

/** Durations in ms: hovers and presses, small state changes, entrances. */
export const DURATION = { fast: 150, base: 200, slow: 300 } as const;

/** The one easing curve (Material's "standard"): quick start, gentle settle. */
export const EASE_STANDARD = "cubic-bezier(0.2, 0, 0, 1)";

export const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/** Gap between two staggered items, and the cap on the whole stagger. */
export const STAGGER_STEP_MS = 40;
export const STAGGER_MAX_MS = 300;

/** The delay of item `index` in a staggered list: `index × step`, capped at `max` (so a long
 * list never waits more than ~300 ms for its last items). Junk input gives 0. */
export function staggerDelay(
  index: number,
  step: number = STAGGER_STEP_MS,
  max: number = STAGGER_MAX_MS,
): number {
  if (!Number.isFinite(index) || index <= 0) return 0;
  if (!Number.isFinite(step) || step <= 0) return 0;
  const cap = Number.isFinite(max) && max > 0 ? max : 0;
  return Math.min(Math.floor(index) * step, cap);
}

/** The delay of item `index` when items from `batchStart` on were appended (Load more): an
 * appended item counts from the first appended one; earlier items keep their first-load delay. */
export function batchStaggerDelay(index: number, batchStart: number): number {
  if (Number.isFinite(batchStart) && batchStart >= 0 && index >= batchStart) {
    return staggerDelay(index - batchStart);
  }
  return staggerDelay(index);
}

/** The inline style that sets an item's enter delay (`animate-enter` reads `--enter-delay`). */
export function enterDelayStyle(delayMs: number): Record<string, string> {
  return { "--enter-delay": `${Math.max(0, Math.round(delayMs))}ms` };
}

type MatchMediaLike = ((query: string) => { matches: boolean }) | null | undefined;

/** Whether the Student asked for less motion. Without `matchMedia` (server, old browser) or
 * when it throws: false (the CSS media query still applies). */
export function prefersReducedMotion(matchMedia: MatchMediaLike): boolean {
  if (typeof matchMedia !== "function") return false;
  try {
    return Boolean(matchMedia(REDUCED_MOTION_QUERY)?.matches);
  } catch {
    return false;
  }
}

/** How to scroll something into view: smooth, or instant under reduced motion. */
export function scrollBehavior(reduced: boolean): "auto" | "smooth" {
  return reduced ? "auto" : "smooth";
}

/** Whether a reveal-on-scroll list starts hidden: only when it begins below the fold (its top at
 * or past the viewport's bottom edge). A list in view, or one already scrolled past (page loaded
 * scrolled down), stays as it is. Junk input: not hidden. */
export function startsBelowFold(rect: { top: number } | null, viewportHeight: number): boolean {
  if (rect === null || !Number.isFinite(rect.top) || !Number.isFinite(viewportHeight)) return false;
  return rect.top >= viewportHeight;
}
