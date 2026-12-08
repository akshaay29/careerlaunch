// The classes of a box that scrolls (or clips) its overflowing content inside itself, pure so
// it can be unit tested with node --test. Used through `<ScrollStrip>`
// (components/ui/scroll-strip.tsx) by every sideways scroller: the Tracker board, its loading
// skeleton and the provider-usage table.

/**
 * `relative` is load-bearing: it makes the box the containing block of absolutely positioned
 * descendants (`sr-only` text such as a board column's "Applications" count label). Without
 * it their containing block is outside the box, its overflow does not clip them, and they
 * stretch the whole document to the content's full width (1731 px on a 412 px phone).
 * `min-w-0` lets a flex parent shrink it below its content's width. `clip`: hide the overflow
 * (a skeleton) instead of scrolling it.
 */
export function scrollStripClass(clip = false): string {
  return `relative min-w-0 ${clip ? "overflow-hidden" : "overflow-x-auto overscroll-x-contain"}`;
}
