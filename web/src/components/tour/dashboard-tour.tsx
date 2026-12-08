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

import { useReducedMotion } from "@/components/motion/use-reduced-motion";
import { Button } from "@/components/ui/button";
import { scrollBehavior } from "@/lib/motion";
import {
  type ResolvedStep,
  TOUR_REPLAY_EVENT,
  TOUR_REPLAY_PARAM,
  TOUR_STEPS,
  type TourStatus,
  nextAvailableIndex,
  readTourMemory,
  resolveTourSteps,
  shouldAutoStart,
  stepCountText,
  tourPlacement,
  wantsReplay,
  writeTourRecord,
} from "@/lib/tour";

/** How often, and for how long at most, the tour waits for the cards to leave their skeletons. */
const SETTLE_POLL_MS = 200;
const SETTLE_MAX_MS = 5000;
/** How long a smooth scroll to the anchor is given before the placement is measured. */
const SCROLL_SETTLE_MS = 350;

const LOADING_CARDS = '[data-testid="dashboard"] [data-card-loading]';

type Active = { steps: ResolvedStep[]; index: number };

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

/**
 * The first-run tour of the dashboard: 4–5 steps in a Radix Popover anchored to the setup
 * checklist, Open feed, Refresh now, the Tracker nav and the account menu (steps without an
 * anchor are skipped). It starts by itself once the cards have loaded when this browser has no
 * record of it (`careerlaunch.tour.v1`), on `?tour=1`, or on the account menu's "Take the tour"
 * (a `careerlaunch:tour` event). Next / Back / Skip; Esc or a click outside skips; Tab stays in
 * the step; focus returns to where it was. An anchor that is off screen even after scrolling
 * turns the step into a bottom sheet.
 */
export function DashboardTour({ ready }: { ready: boolean }) {
  const reduced = useReducedMotion();
  const [active, setActive] = useState<Active | null>(null);
  const [placement, setPlacement] = useState<"anchored" | "sheet">("anchored");
  const titleId = useId();
  const bodyId = useId();
  const contentRef = useRef<HTMLDivElement>(null);
  const primaryRef = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  // Whether this mount was asked to replay (read once: the param is removed right away).
  const replay = useRef<boolean | null>(null);

  // The anchor Popper follows: the step's element, or a point at the bottom centre of the
  // viewport (bottom sheet) when it has no box or is off screen.
  const selector = useRef<string | null>(null);
  const virtualAnchor = useRef({
    getBoundingClientRect(): DOMRect {
      const el = selector.current ? document.querySelector(selector.current) : null;
      const rect = el ? el.getBoundingClientRect() : null;
      if (rect && tourPlacement(rect, viewport()) === "anchored") return rect;
      return new DOMRect(window.innerWidth / 2, window.innerHeight - 8, 0, 0);
    },
  });

  const start = useCallback(() => {
    const steps = resolveTourSteps(TOUR_STEPS, isAvailable);
    if (steps.length === 0) return;
    const focused = document.activeElement;
    returnFocus.current =
      focused instanceof HTMLElement && focused !== document.body ? focused : null;
    setActive({ steps, index: 0 });
  }, []);

  const finish = useCallback((status: TourStatus) => {
    writeTourRecord(safeStorage(), status); // a refusal still closes it
    setActive(null);
  }, []);

  // Auto-start (or replay via ?tour=1) once the dashboard is ready and its cards have loaded.
  useEffect(() => {
    if (!ready) return;
    if (replay.current === null) {
      replay.current = wantsReplay(window.location.search);
      if (replay.current) {
        const url = new URL(window.location.href);
        url.searchParams.delete(TOUR_REPLAY_PARAM);
        window.history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
      }
    }
    if (!replay.current && !shouldAutoStart(readTourMemory(safeStorage()))) return;
    let waited = 0;
    let timer = 0;
    const tick = () => {
      if (document.querySelector(LOADING_CARDS) && waited < SETTLE_MAX_MS) {
        waited += SETTLE_POLL_MS;
        timer = window.setTimeout(tick, SETTLE_POLL_MS);
        return;
      }
      replay.current = false; // once
      start();
    };
    timer = window.setTimeout(tick, SETTLE_POLL_MS);
    return () => window.clearTimeout(timer);
  }, [ready, start]);

  // "Take the tour" from the account menu while the dashboard is open.
  useEffect(() => {
    const onReplay = () => start();
    window.addEventListener(TOUR_REPLAY_EVENT, onReplay);
    return () => window.removeEventListener(TOUR_REPLAY_EVENT, onReplay);
  }, [start]);

  const step = active ? active.steps[active.index] : null;
  const anchor = step?.anchor ?? null;
  const index = active?.index ?? -1;

  // The current anchor: highlighted, scrolled into view, then measured for the placement.
  useLayoutEffect(() => {
    selector.current = anchor;
    if (anchor === null) return;
    const el = document.querySelector<HTMLElement>(anchor);
    if (!el) return;
    el.setAttribute("data-tour-active", "");
    // Only scroll when it is not fully in view (the header's links never need it).
    const rect = el.getBoundingClientRect();
    const inView =
      rect.top >= 0 && rect.left >= 0 && rect.bottom <= window.innerHeight && rect.right <= window.innerWidth;
    if (!inView) {
      el.scrollIntoView({ block: "center", inline: "nearest", behavior: scrollBehavior(reduced) });
    }
    const measure = () => setPlacement(tourPlacement(el.getBoundingClientRect(), viewport()));
    const timer = window.setTimeout(measure, reduced || inView ? 0 : SCROLL_SETTLE_MS);
    window.addEventListener("resize", measure);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("resize", measure);
      el.removeAttribute("data-tour-active");
    };
  }, [anchor, index, reduced]);

  // A new step: keep focus in the popover (on its main button unless it is already inside).
  useEffect(() => {
    if (index < 0) return;
    const id = window.requestAnimationFrame(() => {
      if (!contentRef.current?.contains(document.activeElement)) primaryRef.current?.focus();
    });
    return () => window.cancelAnimationFrame(id);
  }, [index]);

  /** Next (+1) or Back (-1), past any anchor that has vanished since the tour started. */
  function go(direction: 1 | -1) {
    if (!active) return;
    const to = nextAvailableIndex(active.steps, active.index, direction, isAvailable);
    if (to === null) {
      if (direction === 1) finish("completed");
      return;
    }
    setActive({ ...active, index: to });
  }

  /** Tab and Shift+Tab cycle inside the step. */
  function trapTab(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== "Tab") return;
    const nodes = contentRef.current?.querySelectorAll<HTMLElement>(
      "button:not([disabled]), a[href], [tabindex]:not([tabindex='-1'])",
    );
    if (!nodes || nodes.length === 0) return;
    const first = nodes[0];
    const last = nodes[nodes.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }

  const total = active?.steps.length ?? 0;
  const last = active !== null && active.index === total - 1;
  const sheet = placement === "sheet";

  return (
    <Popover.Root
      open={active !== null}
      onOpenChange={(open) => {
        if (!open) finish("skipped"); // Esc, or a click outside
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
              if (back?.isConnected) back.focus({ preventScroll: true });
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
            <p aria-live="polite" className="text-xs font-medium text-muted-foreground" data-testid="dashboard-tour-count">
              {stepCountText(active?.index ?? 0, total)}
            </p>
            <div className="flex flex-col gap-1">
              <h2 id={titleId} className="text-base font-semibold tracking-tight">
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
