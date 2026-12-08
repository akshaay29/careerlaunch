// Run with `npm test` (node --test with TypeScript type stripping).
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  DURATION,
  REDUCED_MOTION_QUERY,
  STAGGER_MAX_MS,
  STAGGER_STEP_MS,
  batchStaggerDelay,
  enterDelayStyle,
  prefersReducedMotion,
  scrollBehavior,
  staggerDelay,
  startsBelowFold,
} from "./motion.ts";

test("durations are the three tokens", () => {
  assert.deepEqual(DURATION, { fast: 150, base: 200, slow: 300 });
});

test("staggerDelay steps by 40 ms and caps the whole stagger at 300 ms", () => {
  assert.equal(staggerDelay(0), 0);
  assert.equal(staggerDelay(1), STAGGER_STEP_MS);
  assert.equal(staggerDelay(5), 200);
  assert.equal(staggerDelay(7), 280);
  assert.equal(staggerDelay(8), STAGGER_MAX_MS);
  assert.equal(staggerDelay(100), STAGGER_MAX_MS);
});

test("staggerDelay ignores junk", () => {
  assert.equal(staggerDelay(-3), 0);
  assert.equal(staggerDelay(Number.NaN), 0);
  assert.equal(staggerDelay(Number.POSITIVE_INFINITY), 0);
  assert.equal(staggerDelay(2.7), 80);
  assert.equal(staggerDelay(3, 0), 0);
  assert.equal(staggerDelay(3, -10), 0);
  assert.equal(staggerDelay(3, 50, 120), 120);
  assert.equal(staggerDelay(3, 50, Number.NaN), 0);
});

test("batchStaggerDelay counts appended items from the first appended one", () => {
  // 20 shown, 20 appended: item 20 is the first of its batch.
  assert.equal(batchStaggerDelay(20, 20), 0);
  assert.equal(batchStaggerDelay(22, 20), 80);
  // Items before the batch keep their first-load delay.
  assert.equal(batchStaggerDelay(3, 20), 120);
  // No batch yet (Infinity): plain stagger.
  assert.equal(batchStaggerDelay(3, Number.POSITIVE_INFINITY), 120);
  assert.equal(batchStaggerDelay(3, -1), 120);
});

test("enterDelayStyle sets --enter-delay in whole ms", () => {
  assert.deepEqual(enterDelayStyle(40), { "--enter-delay": "40ms" });
  assert.deepEqual(enterDelayStyle(-5), { "--enter-delay": "0ms" });
  assert.deepEqual(enterDelayStyle(12.6), { "--enter-delay": "13ms" });
});

test("prefersReducedMotion reads the media query and survives a missing or broken matchMedia", () => {
  let asked = "";
  assert.equal(
    prefersReducedMotion((q) => {
      asked = q;
      return { matches: true };
    }),
    true,
  );
  assert.equal(asked, REDUCED_MOTION_QUERY);
  assert.equal(prefersReducedMotion(() => ({ matches: false })), false);
  assert.equal(prefersReducedMotion(undefined), false);
  assert.equal(prefersReducedMotion(null), false);
  assert.equal(
    prefersReducedMotion(() => {
      throw new Error("no");
    }),
    false,
  );
  assert.equal(prefersReducedMotion((() => null) as unknown as () => { matches: boolean }), false);
});

test("scrollBehavior is instant under reduced motion", () => {
  assert.equal(scrollBehavior(true), "auto");
  assert.equal(scrollBehavior(false), "smooth");
});

test("startsBelowFold: hidden only when the list begins below the viewport", () => {
  assert.equal(startsBelowFold({ top: 900 }, 800), true);
  assert.equal(startsBelowFold({ top: 800 }, 800), true); // exactly at the fold
  assert.equal(startsBelowFold({ top: 799 }, 800), false); // a sliver in view: no flash
  assert.equal(startsBelowFold({ top: 100 }, 800), false);
  assert.equal(startsBelowFold({ top: -2000 }, 800), false); // already scrolled past
  assert.equal(startsBelowFold(null, 800), false);
  assert.equal(startsBelowFold({ top: Number.NaN }, 800), false);
});
