"use client";

import {
  type Announcements,
  type CollisionDetection,
  DndContext,
  type DragEndEvent,
  DragOverlay,
  type DragStartEvent,
  type KeyboardCoordinateGetter,
  KeyboardSensor,
  MeasuringStrategy,
  MouseSensor,
  TouchSensor,
  pointerWithin,
  rectIntersection,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
} from "@dnd-kit/core";
import { cn } from "cn";
import { CalendarClock, ChevronDown, GripVertical, Inbox, RefreshCw } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  type MouseEvent as ReactMouseEvent,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from "react";

import {
  type ApplicationOut,
  type TrackerItemOut,
  listApplications,
  transitionApplication,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { useReducedMotion } from "@/components/motion/use-reduced-motion";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { ScrollStrip } from "@/components/ui/scroll-strip";
import { Skeleton } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import { useToast } from "@/components/ui/toast";
import {
  BOARD_INSTRUCTIONS,
  BOARD_MAX_PAGES,
  BOARD_STALE_MESSAGE,
  type MoveOutcome,
  applyConflict,
  conflictInfo,
  moveOutcome,
  type MoveVia,
  shouldSettle,
  refreshDelay,
  withPendingMoves,
  BOARD_COLUMN_MIN_HEIGHT_CLASS,
  BOARD_SCROLLER_CLASS,
  BOARD_TRUNCATED_MESSAGE,
  acceptingColumns,
  announceCancel,
  announceEnd,
  announceOver,
  announceStart,
  boardEmptyMessage,
  boardQuery,
  canDrop,
  columnHeadingId,
  groupByStatus,
  moveItem,
  movedMessage,
  replaceItem,
  stepColumn,
} from "@/lib/board";
import { formatDate } from "@/lib/listings";
import {
  type ApplicationStatus,
  type TrackerFilters,
  OFFER_CONFIRM_TEXT,
  STATUSES,
  invalidTransitionMessage,
  mergeTrackerPages,
  needsConfirmation,
  statusLabel,
  trackerPath,
} from "@/lib/tracker";

import { StatusBadge } from "./status-badge";

// --------------------------------------------------------------------------- data

type BoardLoad =
  | { kind: "loading" }
  | { kind: "ok"; items: TrackerItemOut[]; truncated: boolean }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

/** Every page (50 at a time, at most 10) of the filtered Applications, all Statuses. */
async function fetchBoard(filters: TrackerFilters): Promise<BoardLoad> {
  let items: TrackerItemOut[] = [];
  let cursor: string | undefined;
  try {
    for (let page = 0; page < BOARD_MAX_PAGES; page += 1) {
      const { data, response } = await listApplications({ query: boardQuery(filters, cursor) });
      if (!data) {
        if (response?.status === 401) return { kind: "signed-out" };
        return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
      }
      items = mergeTrackerPages(items, data.items);
      if (!data.next_cursor) return { kind: "ok", items, truncated: false };
      cursor = data.next_cursor;
    }
    return { kind: "ok", items, truncated: true };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/** A card waiting on the server: its move is in flight, or a 409 froze it until the reload. */
type CardBusy = "moving" | "checking";

function withoutKey<V>(record: Record<string, V>, key: string): Record<string, V> {
  if (!(key in record)) return record;
  const rest = { ...record };
  delete rest[key];
  return rest;
}

/** After a reload: only the cards still moving stay busy (a 409's freeze is over). */
function onlyMoving(
  busy: Record<string, CardBusy>,
  pending: ReadonlyMap<string, ApplicationStatus>,
): Record<string, CardBusy> {
  return Object.fromEntries(
    Object.entries(busy).filter(([id, state]) => state === "moving" && pending.has(id)),
  );
}

/** Pointer drags drop only where the pointer is; keyboard drags (no pointer) use the card's
 * rectangle, which the coordinate getter places inside an accepting column. */
const collisionDetection: CollisionDetection = (args) =>
  args.pointerCoordinates ? pointerWithin(args) : rectIntersection(args);

const HANDLE_ATTR = "data-board-handle";
const LINK_ATTR = "data-board-link";

const OPEN_OVERLAY = '[role="menu"][data-state="open"], [role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]';

/** After the Offer dialog closes: if no menu or dialog is open, make sure the page takes
 * pointer events again (a modal layer that closed under another can leave `none` behind). */
function releasePointerLock() {
  if (document.querySelector(OPEN_OVERLAY)) return;
  if (document.body.style.pointerEvents === "none") document.body.style.pointerEvents = "";
}

/** The card's grip, or its title link when it cannot move (a final card has no grip). */
function cardFocusTarget(id: string): HTMLElement | null {
  const key = CSS.escape(id);
  return (
    document.querySelector<HTMLElement>(`[${HANDLE_ATTR}="${key}"]`) ??
    document.querySelector<HTMLElement>(`[${LINK_ATTR}="${key}"]`)
  );
}

/**
 * Whether focus may go back to a moved card: only when the Student is still "here" (focus on
 * the page body, on what asked for the move, or inside the board) and no menu or dialog is
 * open. Otherwise a late answer would yank focus away from wherever they went.
 */
function mayRestoreFocus(board: HTMLElement | null, from: Element | null): boolean {
  if (document.querySelector(OPEN_OVERLAY)) return false;
  const active = document.activeElement;
  return (
    active === null ||
    active === document.body ||
    (from !== null && active === from) ||
    (board !== null && board.contains(active))
  );
}

function focusHandle(id: string) {
  cardFocusTarget(id)?.focus();
}

// --------------------------------------------------------------------------- a card

function CardBody({ item }: { item: TrackerItemOut }) {
  const deadline = formatDate(item.deadline);
  return (
    <>
      {item.company ? (
        <p className="text-xs text-muted-foreground break-words">{item.company}</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        <StatusBadge status={item.status} />
        {deadline ? (
          <span className="inline-flex items-center gap-1">
            <CalendarClock className="size-3.5" aria-hidden="true" />
            Apply by {deadline}
          </span>
        ) : null}
      </div>
    </>
  );
}

/** The menu of the Statuses this card may move to (the keyboard-friendly way to move it). */
function MoveMenu({
  item,
  onMove,
}: {
  item: TrackerItemOut;
  onMove: (item: TrackerItemOut, to: ApplicationStatus) => void;
}) {
  const chosen = useRef(false);
  const stop = (event: { stopPropagation: () => void }) => event.stopPropagation();
  if (item.allowed_next.length === 0) return null;
  return (
    <DropdownMenu
      // Not modal: a modal menu locks the page's pointer events, and the Offer dialog opening
      // from it could inherit that lock and leave the page unclickable after Cancel.
      modal={false}
      onOpenChange={(open) => {
        if (open) chosen.current = false;
      }}
    >
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2 text-xs"
          // Never start a drag from the menu button.
          onMouseDown={stop}
          onTouchStart={stop}
          onKeyDown={stop}
          aria-label={`Move ${item.title} to…`}
          data-testid={`board-move-${item.id}`}
        >
          Move to…
          <ChevronDown aria-hidden="true" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="min-w-44"
        // The menu is portaled, but React events still bubble to the card: never let a click
        // open the Application or a press start a drag. (pointerdown is left alone: Radix
        // tracks "inside" presses with it on the document.)
        onClick={stop}
        onMouseDown={stop}
        onTouchStart={stop}
        onCloseAutoFocus={(event) => {
          // After a move the card is in another column: focus goes to it instead.
          if (chosen.current) event.preventDefault();
        }}
      >
        <DropdownMenuLabel>Move to</DropdownMenuLabel>
        {item.allowed_next.map((to) => (
          <DropdownMenuItem
            key={to}
            onSelect={() => {
              chosen.current = true;
              onMove(item, to);
            }}
          >
            <StatusBadge status={to} />
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function BoardCard({
  item,
  busy,
  onMove,
  wasDragged,
}: {
  item: TrackerItemOut;
  busy: CardBusy | undefined;
  onMove: (item: TrackerItemOut, to: ApplicationStatus) => void;
  wasDragged: () => boolean;
}) {
  const router = useRouter();
  const finalId = useId();
  // No move offered and none in flight: its Status cannot change (Offer, Rejected, …).
  const final = item.allowed_next.length === 0 && busy === undefined;
  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging } = useDraggable({
    id: item.id,
    disabled: item.allowed_next.length === 0,
  });

  /** A click on the card (not on a link or button) opens the Application, unless it ended a
   * drag. */
  function onClick(event: ReactMouseEvent<HTMLElement>) {
    // Clicks in the portaled "Move to…" menu bubble here through React: not the card's.
    if (!event.currentTarget.contains(event.target as Node)) return;
    if (wasDragged()) {
      event.preventDefault();
      return;
    }
    const target = event.target as HTMLElement;
    if (target.closest("a, button, [role=menuitem]")) return;
    router.push(trackerPath(item.id));
  }

  return (
    <article
      ref={setNodeRef}
      {...listeners}
      onClickCapture={(event) => {
        if (wasDragged()) {
          event.preventDefault();
          event.stopPropagation();
        }
      }}
      onClick={onClick}
      className={cn(
        "card-lift flex cursor-pointer touch-manipulation flex-col gap-2 rounded-lg border bg-card p-3 shadow-xs [--lift:-1px] hover:border-primary/30 hover:shadow-md has-focus-visible:border-primary/30 has-focus-visible:shadow-md",
        isDragging && "opacity-40",
      )}
      data-testid={`board-card-${item.id}`}
    >
      <div className="flex items-start gap-1.5">
        {final ? (
          // Nothing to drag: a plain grip, hidden from assistive tech, keeps the cards aligned.
          <span
            className="-ml-1 flex size-6 shrink-0 items-center justify-center text-muted-foreground opacity-40"
            aria-hidden="true"
          >
            <GripVertical className="size-4" />
          </span>
        ) : (
          <button
            type="button"
            ref={setActivatorNodeRef}
            {...attributes}
            aria-label={`Move ${item.title}, in ${statusLabel(item.status)}`}
            {...{ [HANDLE_ATTR]: item.id }}
            className={cn(
              "-ml-1 flex size-6 shrink-0 items-center justify-center rounded-sm text-muted-foreground outline-none focus-visible:ring-3 focus-visible:ring-ring/40",
              item.allowed_next.length === 0 ? "cursor-default opacity-40" : "cursor-grab active:cursor-grabbing",
            )}
          >
            <GripVertical className="size-4" aria-hidden="true" />
          </button>
        )}
        <h3 className="min-w-0 flex-1 text-sm font-semibold tracking-tight break-words">
          <Link
            href={trackerPath(item.id)}
            className="underline-offset-4 hover:text-primary hover:underline"
            aria-describedby={final ? finalId : undefined}
            {...{ [LINK_ATTR]: item.id }}
          >
            {item.title}
          </Link>
        </h3>
      </div>
      <CardBody item={item} />
      <div className="flex justify-end">
        {busy ? (
          <span className="inline-flex h-7 items-center gap-1.5 px-2 text-xs text-muted-foreground">
            <Spinner className="size-3.5" />
            {busy === "moving" ? "Moving…" : "Checking…"}
          </span>
        ) : final ? (
          <span
            className="inline-flex h-7 items-center px-2 text-xs font-medium text-muted-foreground"
            data-testid={`board-final-${item.id}`}
          >
            Final
            <span id={finalId} className="sr-only">
              : {statusLabel(item.status)} is final, this Application&apos;s Status can&apos;t change any more.
            </span>
          </span>
        ) : (
          <MoveMenu item={item} onMove={onMove} />
        )}
      </div>
    </article>
  );
}

/** What follows the pointer while dragging (no links or menus inside). */
function CardPreview({ item }: { item: TrackerItemOut }) {
  return (
    <div className="flex w-[min(17rem,75vw)] cursor-grabbing flex-col gap-2 rounded-lg border border-primary/40 bg-card p-3 shadow-lg">
      <p className="text-sm font-semibold tracking-tight break-words">{item.title}</p>
      <CardBody item={item} />
    </div>
  );
}

// --------------------------------------------------------------------------- a column

function Column({
  status,
  items,
  active,
  busy,
  settling,
  onSettled,
  onMove,
  wasDragged,
}: {
  status: ApplicationStatus;
  items: TrackerItemOut[];
  active: TrackerItemOut | null;
  busy: Record<string, CardBusy>;
  /** The card that just moved: it settles into place in its new column. */
  settling: string | null;
  onSettled: () => void;
  onMove: (item: TrackerItemOut, to: ApplicationStatus) => void;
  wasDragged: () => boolean;
}) {
  const accepting = active === null || acceptingColumns(active).includes(status);
  const { setNodeRef, isOver } = useDroppable({ id: status, disabled: !accepting });
  const target = active !== null && canDrop(active, status);
  const headingId = columnHeadingId(status);
  return (
    <section
      ref={setNodeRef}
      aria-labelledby={headingId}
      className={cn(
        "flex w-[min(17.5rem,80vw)] shrink-0 snap-start flex-col gap-3 rounded-xl border bg-muted/40 p-3 transition-[opacity,background-color,border-color,box-shadow] duration-(--duration-base) ease-standard",
        BOARD_COLUMN_MIN_HEIGHT_CLASS,
        active !== null && !accepting && "opacity-45",
        target && "border-dashed border-primary/50",
        target && isOver && "border-solid border-primary bg-accent ring-3 ring-primary/15",
      )}
      aria-disabled={active !== null && !accepting ? true : undefined}
      data-testid={`board-column-${status}`}
    >
      <h2
        id={headingId}
        tabIndex={-1}
        className="flex scroll-mt-24 items-center justify-between gap-2 rounded-sm px-1 text-sm font-semibold outline-none focus-visible:ring-3 focus-visible:ring-ring/40"
      >
        {statusLabel(status)}
        <span className="rounded-full bg-background px-2 py-0.5 text-xs font-medium text-muted-foreground tabular-nums">
          {items.length}
          <span className="sr-only"> {items.length === 1 ? "Application" : "Applications"}</span>
        </span>
      </h2>
      {active !== null && !accepting ? (
        <p className="px-1 text-xs text-muted-foreground">Can&apos;t move here</p>
      ) : null}
      {items.length === 0 ? (
        <p className="rounded-lg border border-dashed px-3 py-6 text-center text-xs text-muted-foreground">
          Nothing here
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {items.map((item) => (
            <li
              key={item.id}
              className={cn(settling === item.id && "animate-settle")}
              onAnimationEnd={(event) => {
                if (event.target === event.currentTarget && settling === item.id) onSettled();
              }}
            >
              <BoardCard item={item} busy={busy[item.id]} onMove={onMove} wasDragged={wasDragged} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// --------------------------------------------------------------------------- the board

/**
 * The Tracker as a board: one column per Status in lifecycle order. Cards move by drag and drop
 * (mouse, touch after a 250 ms press, or the keyboard from the grip handle) or by their "Move
 * to…" menu, only to a Status in `allowed_next`; the API stays the authority. A move shows at
 * once; on success the card takes the server's copy (and `onMoved` is called); a 409 freezes
 * it until a reload; a network error or 5xx undoes it. Once the last move in flight settles the
 * board reloads (debounced after successes, at once after a failure), re-applying any move
 * still in flight. Focus returns to the moved card. `focusColumn` scrolls to and
 * focuses one column's heading (the dashboard's count links).
 */
export function TrackerBoard({
  filters,
  focusColumn,
  onMoved,
}: {
  filters: TrackerFilters;
  focusColumn: ApplicationStatus | null;
  onMoved: () => void;
}) {
  const { toast } = useToast();
  const reducedMotion = useReducedMotion();
  const [load, setLoad] = useState<BoardLoad>({ kind: "loading" });
  const [activeId, setActiveId] = useState<string | null>(null);
  const [pendingOffer, setPendingOffer] = useState<{
    item: TrackerItemOut;
    to: ApplicationStatus;
    via: MoveVia;
  } | null>(null);
  const [retrying, setRetrying] = useState(false);
  // Cards with a move in flight ("moving") or frozen by a 409 until the reload ("checking").
  const [busy, setBusy] = useState<Record<string, CardBusy>>({});
  // The card that just moved with Move to…: it settles into its new column. A drag never
  // settles (DragOverlay's drop animation already lands it), nor anything under reduced motion.
  const [settling, setSettling] = useState<string | null>(null);
  if (reducedMotion && settling !== null) setSettling(null);
  // The last reload failed: what is shown may be out of date.
  const [stale, setStale] = useState(false);
  const [refreshing, setRefreshing] = useState(false);

  const mounted = useRef(true);
  const items = load.kind === "ok" ? load.items : [];
  const itemsRef = useRef<TrackerItemOut[]>(items);
  // A reload started before a move settled (or before another reload) is out of date.
  const version = useRef(0);
  // The moves in flight: card id → the Status it is shown in until the server answers.
  const pending = useRef(new Map<string, ApplicationStatus>());
  // A move settled badly while others were in flight: reload at once when the last settles.
  const urgentRefresh = useRef(false);
  const refreshTimer = useRef<number | null>(null);
  // Focus the moved card once rendered in its new column: one request per counter value.
  const [focusRequest, setFocusRequest] = useState<{ id: string; n: number } | null>(null);
  // What had focus when the move was asked for (the grip, a menu item, the dialog's button).
  const focusFrom = useRef<Element | null>(null);
  const boardRef = useRef<HTMLDivElement>(null);
  const dragEndedAt = useRef(0);
  const scrolledTo = useRef<string | null>(null);
  // The card the Offer dialog is about (focus returns to it when the dialog closes).
  const offerCard = useRef<string | null>(null);

  useEffect(() => {
    itemsRef.current = items;
  });

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (refreshTimer.current !== null) window.clearTimeout(refreshTimer.current);
    };
  }, []);

  useEffect(() => {
    const mine = ++version.current;
    fetchBoard(filters).then((next) => {
      if (mounted.current && version.current === mine) setLoad(next);
    });
    // Remounted (key) per filters: one fetch per mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Focus the moved card once it is rendered in its new column, unless the Student has moved
  // on (focus elsewhere, or a menu or dialog open): then the request is dropped.
  useLayoutEffect(() => {
    if (focusRequest === null) return;
    if (mayRestoreFocus(boardRef.current, focusFrom.current)) focusHandle(focusRequest.id);
  }, [focusRequest]);

  function requestFocus(id: string) {
    setFocusRequest((prev) => ({ id, n: (prev?.n ?? 0) + 1 }));
  }

  // `?column=` from the dashboard: scroll to that column and focus its heading, once.
  useEffect(() => {
    if (load.kind !== "ok" || focusColumn === null || scrolledTo.current === focusColumn) return;
    scrolledTo.current = focusColumn;
    const heading = document.getElementById(columnHeadingId(focusColumn));
    heading?.scrollIntoView({
      behavior: reducedMotion ? "auto" : "smooth",
      block: "nearest",
      inline: "start",
    });
    heading?.focus({ preventScroll: true });
  }, [load.kind, focusColumn, reducedMotion]);

  /**
   * The board again, quietly (after moves): what is shown stays until the answer, the moves
   * still in flight are re-applied on top of it, and cards frozen by a 409 take the server's
   * state. A failed reload keeps what is shown and says it may be out of date (Try again).
   */
  const refresh = useCallback(async () => {
    if (refreshTimer.current !== null) {
      window.clearTimeout(refreshTimer.current);
      refreshTimer.current = null;
    }
    const mine = ++version.current;
    setRefreshing(true);
    const next = await fetchBoard(filters);
    if (!mounted.current) return;
    setRefreshing(false);
    if (version.current !== mine) return;
    if (next.kind === "ok") {
      setLoad({ ...next, items: withPendingMoves(next.items, pending.current) });
      setBusy((prev) => onlyMoving(prev, pending.current));
      setStale(false);
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setStale(true);
    }
  }, [filters]);

  /** A move's answer is in: a reload started before it is out of date, and once the last
   * move in flight settles the board reloads once (at once after a failure, else debounced). */
  function settle(id: string, urgent: boolean) {
    pending.current.delete(id);
    version.current += 1;
    if (urgent) urgentRefresh.current = true;
    const delay = refreshDelay(pending.current.size, urgentRefresh.current);
    if (delay === null) return;
    urgentRefresh.current = false;
    if (refreshTimer.current !== null) window.clearTimeout(refreshTimer.current);
    refreshTimer.current = window.setTimeout(() => {
      refreshTimer.current = null;
      void refresh();
    }, delay);
  }

  async function retry() {
    setRetrying(true);
    const mine = ++version.current;
    const next = await fetchBoard(filters);
    if (!mounted.current) return;
    setRetrying(false);
    if (version.current === mine) setLoad(next);
  }

  function setItems(update: (items: TrackerItemOut[]) => TrackerItemOut[]) {
    setLoad((prev) => (prev.kind === "ok" ? { ...prev, items: update(prev.items) } : prev));
  }

  async function move(item: TrackerItemOut, to: ApplicationStatus, via: MoveVia) {
    pending.current.set(item.id, to);
    setBusy((prev) => ({ ...prev, [item.id]: "moving" }));
    focusFrom.current = document.activeElement;
    requestFocus(item.id);
    if (shouldSettle(via, reducedMotion)) setSettling(item.id);
    setItems((list) => moveItem(list, item.id, to));
    const undo = () =>
      setItems((list) =>
        replaceItem(list, { id: item.id, status: item.status, allowed_next: item.allowed_next }),
      );

    let outcome: MoveOutcome;
    let data: ApplicationOut | undefined;
    let error: unknown;
    try {
      const answer = await transitionApplication({
        path: { application_id: item.id },
        body: { status: to },
      });
      data = answer.data;
      error = answer.error;
      outcome = moveOutcome(Boolean(answer.data), answer.response?.status);
    } catch {
      outcome = "unknown";
    }
    if (!mounted.current) return;

    setBusy((prev) => {
      const rest = withoutKey(prev, item.id);
      // Refused: frozen ("Checking…") until the reload says where it really is.
      return outcome === "conflict" ? { ...rest, [item.id]: "checking" } : rest;
    });
    requestFocus(item.id);
    switch (outcome) {
      case "moved":
        if (data) setItems((list) => replaceItem(list, data as Partial<TrackerItemOut> & { id: string }));
        toast(movedMessage(to));
        onMoved();
        break;
      case "signed-out":
        pending.current.delete(item.id);
        setLoad({ kind: "signed-out" });
        return;
      case "conflict":
        setItems((list) => applyConflict(list, item.id, item.status, error));
        toast(invalidTransitionMessage(conflictInfo(error).allowed), "error");
        break;
      case "gone":
        undo();
        toast("This Application no longer exists.", "error");
        break;
      case "unknown":
        // It may or may not have happened: show it unmoved and let the reload tell.
        undo();
        toast(`Could not move ${item.title}. Try again.`, "error");
        break;
    }
    settle(item.id, outcome !== "moved");
  }

  /** A drop or a menu choice: Offer is final, so it asks first. */
  function requestMove(item: TrackerItemOut, to: ApplicationStatus, via: MoveVia = "menu") {
    if (!canDrop(item, to)) return;
    if (needsConfirmation(to)) {
      offerCard.current = item.id;
      // Opened once the menu (if it was the menu) has closed, so the two layers never overlap.
      window.setTimeout(() => {
        if (mounted.current) setPendingOffer({ item, to, via });
      }, 0);
    } else void move(item, to, via);
  }

  const find = useCallback(
    (id: unknown) => itemsRef.current.find((i) => i.id === id) ?? null,
    [],
  );

  /** ←/→ jump to the previous / next column this card may go to; ↑/↓ do nothing. */
  const coordinateGetter = useCallback<KeyboardCoordinateGetter>(
    (event, { active, context, currentCoordinates }) => {
      if (event.code === "ArrowUp" || event.code === "ArrowDown") {
        event.preventDefault();
        return currentCoordinates;
      }
      const direction = event.code === "ArrowRight" ? 1 : event.code === "ArrowLeft" ? -1 : 0;
      if (direction === 0) return undefined;
      event.preventDefault();
      const item = find(active);
      if (!item) return currentCoordinates;
      const current = (context.over?.id as string | undefined) ?? item.status;
      const next = stepColumn(acceptingColumns(item), current, direction);
      const rect = next ? context.droppableRects.get(next) : undefined;
      const card = context.collisionRect;
      if (!rect || !card) return currentCoordinates;
      return { x: rect.left + (rect.width - card.width) / 2, y: rect.top + 48 };
    },
    [find],
  );

  const sensors = useSensors(
    useSensor(MouseSensor, { activationConstraint: { distance: 5 } }),
    // A short press first, so a swipe scrolls the columns instead of dragging a card.
    useSensor(TouchSensor, { activationConstraint: { delay: 250, tolerance: 8 } }),
    useSensor(KeyboardSensor, { coordinateGetter }),
  );

  const announcements: Announcements = {
    onDragStart: ({ active }) => {
      const item = find(active.id);
      return item ? announceStart(item) : undefined;
    },
    onDragOver: ({ active, over }) => {
      const item = find(active.id);
      return item ? announceOver(item, over ? String(over.id) : null) : undefined;
    },
    onDragEnd: ({ active, over }) => {
      const item = find(active.id);
      return item ? announceEnd(item, over ? String(over.id) : null) : undefined;
    },
    onDragCancel: ({ active }) => {
      const item = find(active.id);
      return item ? announceCancel(item) : undefined;
    },
  };

  function onDragStart(event: DragStartEvent) {
    setActiveId(String(event.active.id));
  }

  function onDragEnd(event: DragEndEvent) {
    setActiveId(null);
    dragEndedAt.current = Date.now();
    const item = find(event.active.id);
    const to = event.over ? (String(event.over.id) as ApplicationStatus) : null;
    if (item && to !== null && canDrop(item, to)) requestMove(item, to, "drag");
    else if (item) {
      focusFrom.current = document.activeElement;
      requestFocus(item.id);
    }
  }

  /** True for the click that ends a pointer drag (so dropping never also opens the card). */
  const wasDragged = useCallback(() => Date.now() - dragEndedAt.current < 250, []);

  if (load.kind === "loading") {
    return (
      <ScrollStrip clip role="status" className="flex gap-3" data-testid="board-loading">
        <p className="sr-only">Loading your board…</p>
        {STATUSES.slice(0, 4).map((s) => (
          <div key={s} className="flex w-[min(17.5rem,80vw)] shrink-0 flex-col gap-3 rounded-xl border bg-muted/40 p-3" aria-hidden="true">
            <Skeleton className="h-4 w-1/3" />
            <Skeleton className="h-20 w-full" />
            <Skeleton className="h-20 w-full" />
          </div>
        ))}
      </ScrollStrip>
    );
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          Your session has ended. <LogInAgainLink />
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-col items-start gap-3">
          <p role="alert" className="text-destructive">
            Could not load your board ({load.message}).
          </p>
          <Button type="button" variant="outline" size="sm" disabled={retrying} onClick={retry}>
            {retrying ? <Spinner /> : <RefreshCw aria-hidden="true" />}
            {retrying ? "Loading…" : "Try again"}
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  const columns = groupByStatus(load.items);
  const active = activeId ? (load.items.find((i) => i.id === activeId) ?? null) : null;
  return (
    <div ref={boardRef} className="flex min-w-0 flex-col gap-3" data-testid="tracker-board">
      {load.items.length === 0 ? (
        <div className="flex items-center gap-2 text-sm text-muted-foreground">
          <Inbox className="size-4" aria-hidden="true" />
          {boardEmptyMessage(filters)}
        </div>
      ) : null}
      {stale ? (
        <Alert variant="warning" data-testid="board-stale">
          <AlertDescription className="flex flex-wrap items-center gap-3 text-foreground">
            <span role="alert">{BOARD_STALE_MESSAGE}</span>
            <Button type="button" variant="outline" size="sm" disabled={refreshing} onClick={() => void refresh()}>
              {refreshing ? <Spinner /> : <RefreshCw aria-hidden="true" />}
              {refreshing ? "Loading…" : "Try again"}
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {load.truncated ? (
        <p role="status" className="text-sm text-muted-foreground">
          {BOARD_TRUNCATED_MESSAGE}
        </p>
      ) : null}
      <DndContext
        sensors={sensors}
        collisionDetection={collisionDetection}
        measuring={{ droppable: { strategy: MeasuringStrategy.Always } }}
        accessibility={{
          announcements,
          screenReaderInstructions: { draggable: BOARD_INSTRUCTIONS },
        }}
        onDragStart={onDragStart}
        onDragEnd={onDragEnd}
        onDragCancel={() => {
          setActiveId(null);
          dragEndedAt.current = Date.now();
        }}
      >
        <ScrollStrip
          className={BOARD_SCROLLER_CLASS}
          role="group"
          aria-label="Applications by Status"
        >
          {STATUSES.map((status) => (
            <Column
              key={status}
              status={status}
              items={columns[status]}
              active={active}
              busy={busy}
              settling={settling}
              onSettled={() => setSettling(null)}
              onMove={requestMove}
              wasDragged={wasDragged}
            />
          ))}
        </ScrollStrip>
        <DragOverlay dropAnimation={reducedMotion ? null : undefined}>
          {active ? <CardPreview item={active} /> : null}
        </DragOverlay>
      </DndContext>

      <AlertDialog
        open={pendingOffer !== null}
        onOpenChange={(open) => {
          if (!open) setPendingOffer(null);
        }}
      >
        <AlertDialogContent
          onCloseAutoFocus={(event) => {
            // Back to the card (wherever it now is), not to whatever opened the dialog.
            if (offerCard.current !== null) {
              event.preventDefault();
              focusHandle(offerCard.current);
              offerCard.current = null;
            }
            window.requestAnimationFrame(releasePointerLock);
          }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle>Mark as Offer?</AlertDialogTitle>
            <AlertDialogDescription>{OFFER_CONFIRM_TEXT}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                if (pendingOffer) void move(pendingOffer.item, pendingOffer.to, pendingOffer.via);
              }}
            >
              Mark as Offer
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
