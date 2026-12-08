// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { scrollStripClass } from "./scroll-strip.ts";

function source(path: string): string {
  return readFileSync(new URL(path, import.meta.url), "utf8");
}

test("a scroll strip is the containing block of its sr-only text and can shrink", () => {
  for (const clip of [false, true]) {
    const classes = scrollStripClass(clip).split(/\s+/);
    // Containing block for absolutely positioned (sr-only) descendants, so the overflow clips
    // them and the document stays as wide as the screen.
    assert.ok(classes.includes("relative"), `clip=${clip}`);
    assert.ok(classes.includes("min-w-0"), `clip=${clip}`);
  }
  assert.ok(scrollStripClass().split(/\s+/).includes("overflow-x-auto"));
  assert.ok(scrollStripClass(true).split(/\s+/).includes("overflow-hidden"));
});

test("the ScrollStrip component renders scrollStripClass before any added class", () => {
  const component = source("../components/ui/scroll-strip.tsx");
  assert.match(component, /cn\(scrollStripClass\(clip\), className\)/);
});

test("every sideways scroller is a ScrollStrip (board, its skeleton, provider-usage table)", () => {
  const scrollers: [string, number][] = [
    ["../components/tracker/tracker-board.tsx", 2],
    ["../components/provider-key/provider-usage.tsx", 1],
  ];
  for (const [path, count] of scrollers) {
    const text = source(path);
    assert.match(text, /import \{ ScrollStrip \} from "@\/components\/ui\/scroll-strip";/, path);
    assert.equal(text.match(/<ScrollStrip\b/g)?.length ?? 0, count, path);
    // No hand-rolled scroller next to them (one without `relative` widened the page).
    assert.doesNotMatch(text, /overflow-x-(auto|scroll)/, path);
  }
  assert.match(source("../components/tracker/tracker-board.tsx"), /<ScrollStrip clip\b[^>]*data-testid="board-loading"/);
  assert.match(source("../components/tracker/tracker-board.tsx"), /<ScrollStrip\s+className=\{BOARD_SCROLLER_CLASS\}/);
});
