---
title: 'Release 4: motion, polish and a first-run tour'
type: 'feature'
created: '2026-12-08'
status: 'done'
baseline_commit: 'f4bb783'
route: 'dispatch'
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/implementation-artifacts/spec-dashboard-and-kanban-tracker.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-ui-redesign.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-feed-controls-and-apify-connection.md'
  - '{project-root}/_bmad-output/implementation-artifacts/spec-refresh-now-and-remote-search.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:**
- "I wanted it to be an interactive site." Pages appear in one jump, cards do not answer the pointer, lists pop in all at once, a running Refresh now shows only a spinner, and toasts appear without a transition.
- A Student who has just finished onboarding lands on the dashboard with no guide to what each card does or where the Tracker and the Apify connection live.

**Approach:**
- **A. Motion system:** a few shared tokens (150 / 200 / 300 ms, one standard easing) and CSS utilities in `globals.css` (on top of `tw-animate-css`), with pure helpers in `web/src/lib/motion.ts`. No new dependency.
- **B. Tasteful application** to the shell, cards, feed, dashboard, Tracker board, toasts, Refresh now and the landing page; everything reduced to opacity-only (or nothing) under `prefers-reduced-motion`.
- **C. First-run tour** on `/dashboard`: 4–5 anchored steps built on Radix Popover, stored in localStorage, replayable from the account menu.
- **D. Polish pass:** consistent hover / focus / press states, a nav active indicator, gentle empty states. No layout redesign.

## Boundaries & Constraints

**Always:**
- **Tokens:** `--duration-fast` 150 ms, `--duration-base` 200 ms, `--duration-slow` 300 ms and `--ease-standard` (`cubic-bezier(0.2, 0, 0, 1)`), mirrored as constants in `lib/motion.ts`.
- **Only transform / opacity animate** (plus box-shadow / colour transitions that never move layout). No JavaScript animation loops, no scroll listeners driving motion.
- **Reduced motion:** a global `prefers-reduced-motion: reduce` block turns every enter / slide / scale into a plain fade (tw-animate-css translate / scale / rotate / blur variables neutralised, custom keyframes swapped for a fade or removed), hover lifts and press scales off, smooth scrolling instant. A `useReducedMotion` hook (shared, replaces the board's private one) serves JavaScript decisions (scroll behaviour, the board's drop animation). dnd-kit keeps working (its drop animation stays off under reduced motion, as before).
- **Where:**
  - Route entry: page content inside the app shell fades / rises in (per-segment `template.tsx`; the header never animates; search-param changes never remount).
  - Cards (feed / Listing cards, dashboard cards, Tracker list and board cards, landing feature cards): hover lift (−2 px, −1 px for the large dashboard cards) with a stronger shadow; the same when a control inside has keyboard focus. Buttons press to `scale(0.98)`.
  - Feed: listing cards stagger in on first load and when the results for new controls arrive (40 ms apart, capped at 300 ms in total); "Load more" items stagger from their own first item.
  - Dashboard: card content fades in over its skeleton; the setup progress bar fills from 0; Tracker counts and top matches stagger in.
  - Tracker board: a moved card settles (a short scale) in its new column; columns that accept the dragged card transition their highlight, the one under the pointer gains a ring.
  - Toasts: slide in from the right corner and fade out; swipe right to dismiss (Radix); success / error icons; at most 3.
  - Refresh now: an indeterminate bar under the button while a run starts or runs; a success pulse on the button and a check in the status line when a followed run succeeds.
  - Landing: hero elements rise in on load; feature cards stagger in once when scrolled into view (IntersectionObserver, disconnects after; content already in view on load is left static; without JS everything is visible).
- **Tour:**
  - Steps (in order; anchors are `data-tour` attributes, the first visible candidate wins): 1. setup checklist; 2. top matches → "Open feed"; 3. Refresh now; 4. Tracker nav (desktop link, else the mobile menu button); 5. account menu → Settings → Apify connection (desktop account menu, else the mobile menu button). A step whose anchors are all missing or hidden is skipped; when no step has an anchor the tour does not start.
  - Auto-start: on `/dashboard` once the gate is ready and the cards have left their skeletons (bounded wait, ~5 s), when localStorage has no record under `careerlaunch.tour.v1`. Unreadable or blocked storage never auto-starts (it would nag every visit); junk JSON counts as no record.
  - Next / Back / Skip buttons ("Done" on the last step); Esc and a click outside skip; focus moves to the step's primary button, Tab is trapped in the step, and focus returns afterwards to what had it before. An `aria-live="polite"` line reads "Step 2 of 5". The anchor gets a highlight outline and is scrolled into view (smooth; instant under reduced motion).
  - Finishing writes `{status: "completed"}`, skipping `{status: "skipped"}` (with a timestamp). "Take the tour" in the account menu (desktop and mobile) replays it: on the dashboard at once, elsewhere via `/dashboard?tour=1` (the param is removed from the URL).
  - Mobile / off-screen anchors: if the anchor is still off-screen after scrolling (or has no box), the step renders as a bottom-sheet style popover anchored to the bottom of the viewport.
- Pure helpers with `node --test`: stagger delays, reduced-motion preference, tour step resolution / skipping, storage read / write with junk or unavailable storage, placement.

**Never:**
- A new animation library or a tour library (Radix Popover is already installed through `radix-ui`).
- Server persistence of the tour, a layout redesign, or motion on every element.
- Animating width / height / top / left, or any animation that moves surrounding content.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| First dashboard visit | no `careerlaunch.tour.v1` | tour starts after cards load, "Step 1 of 5" | N/A |
| Set-up Student | setup checklist hidden | 4 steps, "Step 1 of 4" anchored to Open feed | N/A |
| Mobile | desktop nav hidden | Tracker / Settings steps anchor to the menu button | N/A |
| Skip / Esc | any step | `{status:"skipped"}` stored, focus returned | storage write fails: tour closes anyway |
| Blocked storage | `localStorage` throws | no auto-start; replay still works | N/A |
| Junk storage | `"{oops"` | treated as unseen; overwritten on finish | N/A |
| Replay | "Take the tour" on /settings | `/dashboard?tour=1` → tour starts, URL cleaned | N/A |
| Anchor vanishes mid-tour | card re-renders away | step skipped in the direction of travel | none left: tour ends (completed) |
| Reduced motion | OS setting on | fades only; no lifts, no settle, instant scroll | N/A |
| Feed filter change | new controls' results | cards stagger in again | N/A |

</frozen-after-approval>

## Code Map

- `web/src/app/globals.css`: tokens, keyframes, `animate-*` and `card-lift` utilities, reveal and tour-highlight rules, the reduced-motion block.
- `web/src/lib/motion.ts` (+ test): durations, easing, stagger helpers, reduced-motion preference, scroll behaviour.
- `web/src/lib/tour.ts` (+ test): steps, resolution / navigation, storage, placement, replay constants.
- `web/src/components/motion/{use-reduced-motion.ts,reveal-list.tsx}`.
- `web/src/components/tour/dashboard-tour.tsx`, `web/src/components/app-shell/app-shell.tsx` (nav indicator, data-tour anchors, "Take the tour").
- `web/src/app/{dashboard,feed,listings,tracker,settings,onboarding}/template.tsx` + `web/src/components/motion/page-enter.tsx`.
- `web/src/components/ui/{button,toast,progress,empty-state}.tsx`, `web/src/components/listings/listing-card.tsx`, `web/src/components/feed/{feed-view,refresh-button}.tsx`, `web/src/components/dashboard/*`, `web/src/components/tracker/{tracker-board,tracker-view}.tsx`, `web/src/app/page.tsx`.

## Tasks & Acceptance

**Execution:**
- [x] Spec.
- [x] Motion tokens, utilities, reduced-motion block, `lib/motion.ts` + tests, shared hook.
- [x] Shell / button / card / empty-state polish and route entry.
- [x] Toasts.
- [x] Feed stagger; dashboard fades, progress and counts; Refresh now bar and pulse.
- [x] Board settle and column highlight.
- [x] Landing hero and feature reveal.
- [x] Tour helpers + tests; tour UI and replay.

**Acceptance Criteria:**
- Given a Student who has never seen the tour, when they open `/dashboard`, then after the cards load a popover "Step 1 of N" appears next to the first available anchor, and Next / Back / Skip / Esc work from the keyboard with focus kept in the popover and returned afterwards.
- Given a finished or skipped tour, when they open `/dashboard` again, then no tour starts; "Take the tour" in the account menu starts it again.
- Given `prefers-reduced-motion: reduce`, when pages, cards, toasts and the board animate, then only opacity changes (or nothing), and drag and drop still works.
- Given the feed, when filters change or Load more adds items, then the new cards stagger in within 300 ms in total.
- Given the web lint, typecheck, test and build, when they run, then all pass.

## Implementation Notes

- **No new dependency.** Everything is CSS keyframes / transitions (`tw-animate-css` for Radix enter / exit) plus a little React state. `motion` (framer) was considered for list exit animations; it is not needed: nothing here animates out except toasts and popovers, which Radix's `Presence` already handles with `data-state` CSS. That saves ~30 kB and a second animation model.
- **Fill mode `backwards`.** Enter animations hold their first frame during the stagger delay and then let go, so they never pin `translate` / `opacity` after the end (a hover lift on the same element would otherwise fight a filled animation). Enter animations go on list wrappers (`li`), lifts on the cards inside.
- **Stagger:** `staggerDelay(i) = min(i × 40 ms, 300 ms)`; `batchStaggerDelay(i, from)` counts from the first appended item so Load more items don't wait 300 ms. The feed's list is keyed by the controls its results are for, so new results replay the stagger while a Refresh-now reload (same controls) only animates new cards.
- **Route entry** uses per-segment `template.tsx` (dashboard, feed, listings, tracker, settings, onboarding): Next remounts a template when its child segment changes, never on search params, and the template sits inside the layout, so only the content inside `main` animates. The wrapper repeats `main`'s `flex-col gap-8` so spacing is unchanged.
- **Lift:** `card-lift` (transition on translate / shadow / border / opacity; the `translate` only under `hover: hover` and no reduced motion, or when a descendant has `:focus-visible`). Board cards use it too: dnd-kit measures the node at pick-up, so 2 px of lift is harmless, and the drag preview is a separate overlay.
- **Press:** the button's `active:translate-y-px` became `motion-safe:active:scale-[0.98]` (still not on menu triggers, `aria-haspopup`).
- **Nav indicator:** a 2 px bar under the active desktop link (scale-x / opacity transition on `aria-current`), sitting on the header's bottom border.
- **Progress:** the indicator is a full-width bar translated by `pct − 100%` (transform instead of width) and fills from 0 on mount (`animate-progress-in`); later changes transition.
- **Refresh now:** the indeterminate bar is absolutely positioned under the button (no layout change); shown while starting or a run is in flight. A followed run that succeeds pulses the button's ring once (`onAnimationEnd` clears it) and prefixes the status line with a check icon.
- **Board settle:** a move (drop or Move to…) marks the card; its `li` (remounted in the new column) plays `animate-settle` (scale 0.96 → 1.01 → 1, 300 ms). The drop overlay animation is unchanged (off under reduced motion).
- **Toasts:** Radix `data-state` / `data-swipe` classes in the shadcn pattern (slide in from the right, fade + slide out, swipe follows the finger and snaps back on cancel). The provider already keeps at most three and has success / error icons.
- **Landing reveal:** `RevealList` observes its `ul` once: on the first callback a list already in view stays static (no flash), one below the fold is hidden (`data-reveal="waiting"`, opacity only) until it intersects, then its children stagger in (`--enter-delay` set per item on the server) and the observer disconnects.
- **Tour details:**
  - Rendered by `DashboardView` (`<DashboardTour ready>`); waits for `[data-card-loading]` skeletons to clear inside the dashboard, polling every 200 ms for up to 5 s, then starts with whatever is there.
  - Radix Popover with a virtual anchor (`Popover.Anchor virtualRef`; its rect is re-read by Popper on scroll / resize, and falls back to the bottom-centre point whenever the element is off screen), `modal={false}` (a modal popover would lock scrolling and add scrollbar padding, a layout shift), with its own Tab trap; `onFocusOutside` is prevented (focus moving out never closes it), a pointer down outside skips.
  - Each step re-checks its anchor when shown; a vanished anchor moves on in the direction of travel (`nextAvailableIndex`), and none left finishes the tour.
  - The anchor is scrolled into view only when it is not fully visible. Bottom-sheet mode: after scrolling (instant, or ~350 ms for smooth), `tourPlacement(rect, viewport)` says `sheet` when the anchor has no box or is outside the viewport; the virtual anchor then becomes a point at the bottom centre and the popover opens above it at nearly full width.
  - Replay from the account menu waits for the menu's close auto-focus (so the menu returning focus to its trigger never fights the tour's focus), then dispatches `careerlaunch:tour` on `/dashboard` or navigates to `/dashboard?tour=1`. The dashboard reads and strips `?tour` with `history.replaceState`.
  - Every Student without a record sees it once, including existing users (the intent is a first-run guide for new Students; an existing user seeing it once is acceptable and it is skippable).
- **Polish:** page headers already share `PageHeader` and `main`'s 32 px gap; nothing to change there. Empty states fade / rise in. Feed and Tracker list cards share the lift and focus treatment.
- **Review fixes (PR #32)** — these supersede the bullets above where they differ:
  - *Tour anchor tracking:* each step gets a fresh virtual anchor object with `contextElement` set to the real element (set in the layout effect, which runs before Popper's anchor effect in the same commit), so floating-ui's `autoUpdate` follows the element's scroll parents and size. Popover.Content is deliberately *not* keyed by step: remounting it would fire Radix's close/open auto-focus on every step.
  - *Breakpoint changes:* resolved steps keep their whole `anchors` list. `nextAvailableIndex` returns `{ index, anchor }` with the anchor re-resolved; on resize `reresolveCurrent` re-picks the current step's anchor (else the next, else an earlier step) and the highlight moves with it. No anchor at all leaves the popover as a bottom sheet rather than closing it.
  - *Sheet vs anchored:* one computation, `tourAnchorBox(rect, viewport)`, feeds both the virtual anchor's rect and the popover's width. It is re-measured (state only, rAF-throttled) on passive capture `scroll`, on `scrollend`, on resize, and once by a 600 ms fallback timer for browsers without `scrollend`.
  - *Screen readers:* heading focus + live count. Next / Back / a resize moving the step focus the step heading (`tabIndex=-1`, `aria-describedby` the body); the opening step focuses Next as before. The count paragraph is one `aria-live="polite" aria-atomic` region whose screen-reader text is `stepAnnouncement` ("Step 5 of 5. Last step: Done closes the tour."), which covers the Next → Done label change. The Tab trap also wraps Shift+Tab from the heading.
  - *Clicking the highlighted element:* keeps the tour open (the click still reaches it, e.g. Refresh now starts a run); on the last step it completes the tour. A click anywhere else skips, and focus stays where the Student clicked. Leaving the dashboard mid-tour (e.g. a highlighted link) records it as skipped, so it does not auto-start again.
  - *Focus fallback:* when there is nothing to return to (auto-start) or it is gone / hidden, focus goes to `#main` (given `tabindex="-1"`, `preventScroll`).
  - *Exit animation:* the tour state keeps its steps with `open: false` after closing, so Popover.Content stays rendered and Radix Presence plays the `data-[state=closed]` fade; under reduced motion that is the global plain fade.
  - *Auto-start gate:* `tourRequest` / `startsAfterSettle`. The dashboard passes `canAutoStart` only when Preferences were actually read; after the cards settle, any `[data-card-problem]` (CardProblem's error / signed-out alert) cancels an auto-start. "Take the tour" on `/dashboard` sets a pending replay that the same effect consumes after the same settle wait (a replay ignores card problems).
  - *Highlight:* outline only (no `border-radius` override).
  - *Landing hero:* the `h1` and lead paragraph use `animate-rise` (translate only, no opacity, so the LCP text paints at once) and do not animate at all under reduced motion; the badge and buttons keep `animate-enter`.
  - *Reduced motion:* the nav indicator, progress indicator and toast swipe-cancel transitions are `motion-safe:`. The refresh pulse and the board settle are never set under reduced motion (and a set flag is cleared when it turns on).
  - *Board settle:* only after a Move to… menu move (`shouldSettle(via, reduced)`); pointer / keyboard drags already land with DragOverlay's drop animation, so they do not settle on top of it. An Offer confirmation keeps the original `via`.
  - *RevealList:* the start state comes from the list's box on mount (`startsBelowFold`): only a list whose top is at or below the fold is hidden and observed; a list in view or already scrolled past is left alone (no negative rootMargin in that decision).
  - *Print:* revealed list items are forced visible and unanimated, the tour highlight outline is dropped and the tour popover (`data-tour-popover`) is hidden.
  - *Anchor guard test:* `tour.test.ts` reads the component sources and asserts every `TOUR_STEPS` `data-tour` value appears as a `data-tour` / `tour` attribute, so a rename fails CI.

## Spec Change Log

## Review Triage Log

## Verification

**Commands:**
- `cd web && npm run lint && npm run typecheck && npm test && npm run build`
- `cd web && npx next start` and fetch `/`, `/login`, `/dashboard` (no 500s).
