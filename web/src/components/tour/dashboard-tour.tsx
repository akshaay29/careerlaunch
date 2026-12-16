"use client";

import { cn } from "cn";
import { ArrowLeft, ArrowRight, Check } from "lucide-react";
import { Popover } from "radix-ui";
import {
  type KeyboardEvent as ReactKeyboardEvent,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import { listProviderKeys } from "@/api";
import { useReducedMotion } from "@/components/motion/use-reduced-motion";
import { Button } from "@/components/ui/button";
import { scrollBehavior } from "@/lib/motion";
import { apifyKeyState } from "@/lib/provider-keys";
import {
  type ResolvedStep,
  TOUR_REPLAY_EVENT,
  TOUR_REPLAY_PARAM,
  type TourStatus,
  nextAvailableIndex,
  readTourMemory,
  reresolveCurrent,
  resolveTourSteps,
  startsAfterSettle,
  stepAnnouncement,
  stepCountText,
  tourAnchorBox,
  tourRequest,
  type TourApifyState,
  tourSteps,
  wantsReplay,
  withStepAnchor,
  writeTourRecord,
} from "@/lib/tour";

/** How often, and for how long at most, the tour waits for the cards to leave their skeletons. */
const SETTLE_POLL_MS = 200;
const SETTLE_MAX_MS = 5000;
/** Placement is re-measured on `scrollend`; this is the fallback for browsers without it. */
const SCROLL_FALLBACK_MS = 600;

const LOADING_CARDS = '[data-testid="dashboard"] [data-card-loading]';
/** A card showing an error or "session ended" (see CardProblem). */
const PROBLEM_CARDS = '[data-testid="dashboard"] [data-card-problem]';

/** The tour: its steps, the current one, and whether it is open. It stays set after closing so
 * the last step can play its exit animation. */
type Active = { steps: readonly ResolvedStep[]; index: number; open: boolean };

type VirtualAnchor = { getBoundingClientRect(): DOMRect; contextElement?: Element };

/** An anchor counts when it exists and has a box (display: none elements have none). */
function isAvailable(selector: string): boolean {
  const el = document.querySelector(selector);
  return el instanceof HTMLElement && el.getClientRects().length > 0;
}

function safeStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function viewport() {
  return { width: window.innerWidth, height: window.innerHeight };
}

/** The anchor Popper follows for an element: its box, or a bottom-centre point (bottom sheet).
 * `contextElement` lets floating-ui's autoUpdate watch the element's scroll parents and size. */
function virtualAnchorFor(el: Element | null, selector: string | null): VirtualAnchor {
  return {
    contextElement: el ?? undefined,
    getBoundingClientRect() {
      const current = el?.isConnected ? el : selector ? document.querySelector(selector) : null;
      const box = tourAnchorBox(current ? current.getBoundingClientRect() : null, viewport());
      return new DOMRect(box.x, box.y, box.width, box.height);
    },
  };
}

/** Where focus goes when the tour ends with nowhere to return to (it started by itself). */
function focusMain() {
  const main = document.getElementById("main");
  if (!main) return;
  if (!main.hasAttribute("tabindex")) main.setAttribute("tabindex", "-1");
  main.focus({ preventScroll: true });
}

/**
 * The first-run tour of the dashboard: 4–5 steps in a Radix Popover anchored to the setup
 * checklist, Open feed, Refresh now, the Tracker nav and the account menu (steps without an
 * anchor are skipped; each step re-picks its best anchor on Next / Back and on resize, so a
 * breakpoint change moves it from the desktop nav to the menu button). It starts by itself once
 * the cards have loaded, when Preferences were read, no card shows a problem and this browser has
 * no record of it (`careerlaunch.tour.v1`); `?tour=1` and the account menu's "Take the tour" (a
 * `careerlaunch:tour` event) replay it after the same wait. Next / Back / Skip; Esc skips; a click
 * outside skips (focus stays where it was clicked), a click on the highlighted element keeps the
 * tour open (on the last step it completes it). Tab stays in the step; a new step moves focus to
 * its heading and a live region reads the count. An anchor off screen (even after scrolling)
 * turns the step into a bottom sheet.
 */
export function DashboardTour({ ready, canAutoStart }: { ready: boolean; canAutoStart: boolean }) {
  const reduced = useReducedMotion();
  const [active, setActive] = useState<Active | null>(null);
  const [placement, setPlacement] = useState<"anchored" | "sheet">("anchored");
  // Bumped by "Take the tour": the start effect then waits for the cards like an auto-start.
  const [replayTick, setReplayTick] = useState(0);
  const titleId = useId();
  const bodyId = useId();
  const contentRef = useRef<HTMLDivElement>(null);
  const primaryRef = useRef<HTMLButtonElement>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  // A replay was asked for (?tour=1 or "Take the tour") and has not started yet.
  const pendingReplay = useRef(false);
  const urlChecked = useRef(false);
  // The tour was closed by a click outside: focus stays where the Student clicked.
  const closedByPointer = useRef(false);
  // The next step change came from Next / Back / a resize: focus goes to its heading.
  const focusHeading = useRef(false);
  const activeRef = useRef<Active | null>(null);
  useEffect(() => {
    activeRef.current = active;
  }, [active]);

  const virtualAnchor = useRef<VirtualAnchor>(virtualAnchorFor(null, null));

  // spec-fresher-polish: whether an Apify key is connected (the last step's wording); read once.
  const apifyConnected = useRef<TourApifyState>("none");
  useEffect(() => {
    let active = true;
    listProviderKeys()
      .then(({ data }) => {
        if (active && data) apifyConnected.current = apifyKeyState(data);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  const start = useCallback(() => {
    const steps = resolveTourSteps(tourSteps(apifyConnected.current), isAvailable);
    if (steps.length === 0) return;
    const focused = document.activeElement;
    returnFocus.current =
      focused instanceof HTMLElement && focused !== document.body ? focused : null;
    closedByPointer.current = false;
    setActive({ steps, index: 0, open: true });
  }, []);

  const finish = useCallback((status: TourStatus) => {
    writeTourRecord(safeStorage(), status); // a refusal still closes it
    setActive((prev) => (prev && prev.open ? { ...prev, open: false } : prev));
  }, []);

  // Leaving the dashboard mid-tour (e.g. through a highlighted link) counts as skipping it.
  useEffect(
    () => () => {
      if (activeRef.current?.open) writeTourRecord(safeStorage(), "skipped");
    },
    [],
  );

  // "Take the tour" from the account menu while the dashboard is open.
  useEffect(() => {
    const onReplay = () => {
      pendingReplay.current = true;
      setReplayTick((n) => n + 1);
    };
    window.addEventListener(TOUR_REPLAY_EVENT, onReplay);
    return () => window.removeEventListener(TOUR_REPLAY_EVENT, onReplay);
  }, []);

  // Auto-start or replay, once the dashboard is ready and its cards have left their skeletons.
  useEffect(() => {
    if (!ready) return;
    if (!urlChecked.current) {
      urlChecked.current = true;
      if (wantsReplay(window.location.search)) {
        pendingReplay.current = true;
        const url = new URL(window.location.href);
        url.searchParams.delete(TOUR_REPLAY_PARAM);
        window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
      }
    }
    const request = tourRequest({
      replay: pendingReplay.current,
      canAutoStart,
      memory: readTourMemory(safeStorage()),
    });
    if (request === null) return;
    if (request === "auto" && activeRef.current?.open) return;
    let waited = 0;
    let timer = 0;
    const tick = () => {
      if (document.querySelector(LOADING_CARDS) && waited < SETTLE_MAX_MS) {
        waited += SETTLE_POLL_MS;
        timer = window.setTimeout(tick, SETTLE_POLL_MS);
        return;
      }
      if (!startsAfterSettle(request, document.querySelector(PROBLEM_CARDS) !== null)) return;
      pendingReplay.current = false;
      start();
    };
    timer = window.setTimeout(tick, SETTLE_POLL_MS);
    return () => window.clearTimeout(timer);
  }, [ready, canAutoStart, replayTick, start]);

  const open = active?.open ?? false;
  const step = active ? active.steps[active.index] : null;
  const anchor = open && step ? step.anchor : null;
  const index = active?.index ?? -1;

  // The current anchor: highlighted, given to Popper, scrolled into view if needed, and
  // measured for the placement on scroll, scrollend and resize (a resize also re-picks it).
  useLayoutEffect(() => {
    if (anchor === null) return;
    const el = document.querySelector<HTMLElement>(anchor);
    virtualAnchor.current = virtualAnchorFor(el, anchor);
    if (!el) return;
    el.setAttribute("data-tour-active", "");

    let frame = 0;
    const measure = () => {
      window.cancelAnimationFrame(frame);
      frame = window.requestAnimationFrame(() => {
        setPlacement(tourAnchorBox(el.isConnected ? el.getBoundingClientRect() : null, viewport()).placement);
      });
    };
    const onResize = () => {
      const current = activeRef.current;
      if (current?.open) {
        const to = reresolveCurrent(current.steps, current.index, isAvailable);
        if (to !== null && (to.index !== current.index || to.anchor !== current.steps[current.index].anchor)) {
          if (to.index !== current.index) focusHeading.current = true;
          setActive({ ...current, steps: withStepAnchor(current.steps, to.index, to.anchor), index: to.index });
          return; // the effect re-runs for the new anchor
        }
      }
      measure();
    };

    // Only scroll when it is not fully in view (the header's links never need it).
    const rect = el.getBoundingClientRect();
    const inView =
      rect.top >= 0 && rect.left >= 0 && rect.bottom <= window.innerHeight && rect.right <= window.innerWidth;
    if (!inView) {
      el.scrollIntoView({ block: "center", inline: "nearest", behavior: scrollBehavior(reduced) });
    }
    measure();
    const fallback = window.setTimeout(measure, inView ? 0 : SCROLL_FALLBACK_MS);
    const passive = { passive: true, capture: true } as const;
    window.addEventListener("scroll", measure, passive);
    window.addEventListener("scrollend", measure, passive);
    window.addEventListener("resize", onResize);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(fallback);
      window.removeEventListener("scroll", measure, passive);
      window.removeEventListener("scrollend", measure, passive);
      window.removeEventListener("resize", onResize);
      el.removeAttribute("data-tour-active");
    };
  }, [anchor, index, reduced]);

  // A new step reached with Next / Back (or a resize): focus its heading, which reads its title
  // and body (the live region reads the count).
  useEffect(() => {
    if (index < 0 || !focusHeading.current) return;
    focusHeading.current = false;
    const id = window.requestAnimationFrame(() => headingRef.current?.focus({ preventScroll: true }));
    return () => window.cancelAnimationFrame(id);
  }, [index]);

  /** Next (+1) or Back (-1), past any step whose anchors have all vanished since it started. */
  function go(direction: 1 | -1) {
    if (!active) return;
    const to = nextAvailableIndex(active.steps, active.index, direction, isAvailable);
    if (to === null) {
      if (direction === 1) finish("completed");
      return;
    }
    focusHeading.current = true;
    setActive({ ...active, steps: withStepAnchor(active.steps, to.index, to.anchor), index: to.index });
  }

  /** Tab and Shift+Tab cycle inside the step (from the heading too). */
  function trapTab(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== "Tab") return;
    const nodes = Array.from(
      contentRef.current?.querySelectorAll<HTMLElement>(
        "button:not([disabled]), a[href], [tabindex]:not([tabindex='-1'])",
      ) ?? [],
    );
    if (nodes.length === 0) return;
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    const current = document.activeElement as HTMLElement | null;
    if (event.shiftKey && (current === first || !nodes.includes(current as HTMLElement))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && current === last) {
      event.preventDefault();
      first.focus();
    }
  }

  const total = active?.steps.length ?? 0;
  const last = active !== null && active.index === total - 1;
  const sheet = placement === "sheet";

  return (
    <Popover.Root
      open={open}
      onOpenChange={(next) => {
        if (!next) finish("skipped"); // Esc, or a click outside
      }}
    >
      <Popover.Anchor virtualRef={virtualAnchor} />
      <Popover.Portal>
        {step ? (
          <Popover.Content
            ref={contentRef}
            side="bottom"
            align="center"
            sideOffset={12}
            collisionPadding={12}
            aria-labelledby={titleId}
            aria-describedby={bodyId}
            onOpenAutoFocus={(event) => {
              event.preventDefault();
              primaryRef.current?.focus();
            }}
            onCloseAutoFocus={(event) => {
              event.preventDefault();
              const back = returnFocus.current;
              returnFocus.current = null;
              if (closedByPointer.current) {
                closedByPointer.current = false;
                return; // focus stays where the Student clicked
              }
              if (back?.isConnected && back.getClientRects().length > 0) back.focus({ preventScroll: true });
              else focusMain();
            }}
            onPointerDownOutside={(event) => {
              const target = event.target instanceof Node ? event.target : null;
              const el = anchor ? document.querySelector(anchor) : null;
              if (el && target && el.contains(target)) {
                // The highlighted element: using it keeps the tour open, or completes it on
                // the last step (the click still reaches the element).
                event.preventDefault();
                if (last) {
                  closedByPointer.current = true;
                  finish("completed");
                }
                return;
              }
              closedByPointer.current = true; // onOpenChange(false) then skips it
            }}
            // Focus leaving (e.g. the account menu handing focus back) never closes it.
            onFocusOutside={(event) => event.preventDefault()}
            onKeyDown={trapTab}
            className={cn(
              "z-50 flex flex-col gap-3 rounded-xl border bg-popover p-4 text-popover-foreground shadow-lg outline-none",
              "duration-(--duration-base) ease-standard data-[state=open]:animate-in data-[state=open]:fade-in-0 data-[state=open]:zoom-in-95 data-[side=bottom]:slide-in-from-top-2 data-[side=top]:slide-in-from-bottom-2 data-[state=closed]:animate-out data-[state=closed]:fade-out-0",
              sheet ? "w-[calc(100vw-1.5rem)] max-w-lg" : "w-[min(22rem,calc(100vw-2rem))]",
            )}
            data-testid="dashboard-tour"
            data-tour-popover=""
            data-placement={placement}
          >
            <p
              aria-live="polite"
              aria-atomic="true"
              className="text-xs font-medium text-muted-foreground"
              data-testid="dashboard-tour-count"
            >
              <span aria-hidden="true">{stepCountText(active?.index ?? 0, total)}</span>
              <span className="sr-only">{stepAnnouncement(active?.index ?? 0, total)}</span>
            </p>
            <div className="flex flex-col gap-1">
              <h2
                ref={headingRef}
                id={titleId}
                tabIndex={-1}
                aria-describedby={bodyId}
                className="text-base font-semibold tracking-tight outline-none"
              >
                {step.title}
              </h2>
              <p id={bodyId} className="text-sm text-muted-foreground">
                {step.body}
              </p>
            </div>
            <div className="flex items-center gap-2 pt-1">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="-ml-2 text-muted-foreground"
                onClick={() => finish("skipped")}
                data-testid="dashboard-tour-skip"
              >
                Skip tour
              </Button>
              <div className="ml-auto flex items-center gap-2">
                {active && active.index > 0 ? (
                  <Button type="button" variant="outline" size="sm" onClick={() => go(-1)}>
                    <ArrowLeft aria-hidden="true" />
                    Back
                  </Button>
                ) : null}
                <Button
                  ref={primaryRef}
                  type="button"
                  size="sm"
                  onClick={() => go(1)}
                  data-testid="dashboard-tour-next"
                >
                  {last ? "Done" : "Next"}
                  {last ? <Check aria-hidden="true" /> : <ArrowRight aria-hidden="true" />}
                </Button>
              </div>
            </div>
          </Popover.Content>
        ) : null}
      </Popover.Portal>
    </Popover.Root>
  );
}
