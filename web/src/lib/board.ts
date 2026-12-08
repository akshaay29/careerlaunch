// The Tracker board (Release 3): view selection, columns, drop rules, keyboard stepping and
// screen-reader announcements. Pure, so they can be unit tested with node --test.
// Relative imports: node --test cannot resolve the "@/" alias.
import type { TrackerItemOut } from "../api/types.gen.ts";
import { TRACKER_PATH } from "./auth-paths.ts";
import {
  type ApplicationStatus,
  type TrackerFilters,
  type TrackerQuery,
  STATUSES,
  serializeTrackerFilters,
  statusLabel,
  trackerEmptyMessage,
  trackerQuery,
} from "./tracker.ts";

// --------------------------------------------------------------------------- the view

export type TrackerViewMode = "list" | "board";

export const VIEW_PARAM = "view";
/** `?column=applied` scrolls the board to that column (the dashboard's count links). */
export const COLUMN_PARAM = "column";
/** The last view chosen, used when the URL names none. */
export const VIEW_STORAGE_KEY = "careerlaunch.tracker-view";
/** With no URL value and nothing remembered: the list, so existing users are not surprised. */
export const DEFAULT_VIEW: TrackerViewMode = "list";

type ParamValue = string | string[] | null | undefined;

function firstValue(value: ParamValue): string | null {
  if (value == null) return null;
  return Array.isArray(value) ? (value[0] ?? null) : value;
}

/** `board` or `list` (the first value when repeated), else null. */
export function parseView(value: ParamValue): TrackerViewMode | null {
  const v = firstValue(value);
  return v === "board" || v === "list" ? v : null;
}

/** The view to show: the URL's, else the remembered one, else the list. */
export function resolveView(
  fromUrl: TrackerViewMode | null,
  stored: string | null | undefined,
): TrackerViewMode {
  return fromUrl ?? parseView(stored) ?? DEFAULT_VIEW;
}

/** A known Status to scroll the board to, else null. */
export function parseColumn(value: ParamValue): ApplicationStatus | null {
  const v = firstValue(value);
  return STATUSES.find((s) => s === v) ?? null;
}

/** The filters a view uses: the board has a column per Status, so it drops the Status filter. */
export function filtersForView(filters: TrackerFilters, view: TrackerViewMode): TrackerFilters {
  return view === "board" && filters.statuses.length > 0 ? { ...filters, statuses: [] } : filters;
}

/** `/tracker` with the filters the view uses and the view (always named, so a shared link
 * opens the same view whatever the other browser remembers). The board's links never carry
 * `status`. */
export function trackerViewHref(filters: TrackerFilters, view: TrackerViewMode): string {
  const params = new URLSearchParams(serializeTrackerFilters(filtersForView(filters, view)));
  params.set(VIEW_PARAM, view);
  return `${TRACKER_PATH}?${params.toString()}`;
}

/** Shown above the board when a Status filter was set (in the URL, or before switching from
 * the list). */
export const BOARD_STATUS_FILTER_NOTE =
  "Status filters don't apply to the board: every Status has its own column.";

/** The empty board's message: the Status filter never applies there, so only the company and
 * date filters can make it "No Applications match these filters". */
export function boardEmptyMessage(filters: TrackerFilters): string {
  return trackerEmptyMessage({ ...filters, statuses: [] });
}

/** The board, scrolled to one Status's column. */
export function boardColumnHref(status: ApplicationStatus): string {
  return `${TRACKER_PATH}?${VIEW_PARAM}=board&${COLUMN_PARAM}=${status}`;
}

/** The DOM id of a column's heading (the scroll / focus target). */
export function columnHeadingId(status: ApplicationStatus): string {
  return `board-column-${status}`;
}

// --------------------------------------------------------------------------- layout

/**
 * The column strip: the only thing on the board that scrolls sideways, with snap on phones.
 * `relative` is load-bearing: it makes the strip the containing block of the absolutely
 * positioned `sr-only` text inside the columns (each column's "Applications" count label).
 * Without it their containing block is outside the strip, its overflow does not clip them, and
 * they stretch the whole document to the strip's full width (1731 px on a 412 px phone).
 * `min-w-0` lets a flex parent shrink it below its columns' width.
 */
export const BOARD_SCROLLER_CLASS =
  "relative -mx-4 flex min-w-0 snap-x snap-mandatory gap-3 overflow-x-auto overscroll-x-contain px-4 pb-3 sm:-mx-6 sm:px-6 md:snap-none";

// --------------------------------------------------------------------------- loading

/** Pages of the API's maximum, at most 10 of them (500 Applications) on the board. */
export const BOARD_PAGE_SIZE = 50;
export const BOARD_MAX_PAGES = 10;
export const BOARD_TRUNCATED_MESSAGE = `The board shows your ${
  BOARD_PAGE_SIZE * BOARD_MAX_PAGES
} most recently saved Applications. Use the list view to see the rest.`;

/** The `listApplications` query for a board page: every Status (each has its column); the
 * company and date filters still apply. */
export function boardQuery(filters: TrackerFilters, cursor?: string): TrackerQuery {
  return trackerQuery({ ...filters, statuses: [] }, cursor, BOARD_PAGE_SIZE);
}

// --------------------------------------------------------------------------- columns and moves

export type BoardItem = Pick<TrackerItemOut, "id" | "title" | "status" | "allowed_next">;

/** Every Status's column, in lifecycle order, keeping the items' order within each. */
export function groupByStatus<T extends Pick<BoardItem, "status">>(
  items: readonly T[],
): Record<ApplicationStatus, T[]> {
  const columns = Object.fromEntries(STATUSES.map((s) => [s, [] as T[]])) as Record<
    ApplicationStatus,
    T[]
  >;
  for (const item of items) columns[item.status]?.push(item);
  return columns;
}

/** Whether dropping `item` on `to` is a move the API allows (never its own Status). */
export function canDrop(item: Pick<BoardItem, "status" | "allowed_next">, to: string): boolean {
  return to !== item.status && (item.allowed_next as readonly string[]).includes(to);
}

/** The columns that accept `item` while it is dragged: the allowed ones and its own (a no-op
 * drop). */
export function acceptingColumns(
  item: Pick<BoardItem, "status" | "allowed_next">,
): ApplicationStatus[] {
  return STATUSES.filter((s) => s === item.status || canDrop(item, s));
}

/**
 * The column a keyboard drag steps to from `current` (← -1, → +1): the nearest ACCEPTING one
 * in that direction, so a keyboard drag never lands on a refused column; null at the end.
 */
export function stepColumn(
  accepting: readonly string[],
  current: string,
  direction: -1 | 1,
): ApplicationStatus | null {
  const index = STATUSES.indexOf(current as ApplicationStatus);
  if (index < 0) return null;
  for (let i = index + direction; i >= 0 && i < STATUSES.length; i += direction) {
    if (accepting.includes(STATUSES[i])) return STATUSES[i];
  }
  return null;
}

/** The optimistic board after moving `id` to `to`. Its `allowed_next` is emptied until the
 * server answers, so no further move is based on a guess. */
export function moveItem<T extends BoardItem>(items: readonly T[], id: string, to: ApplicationStatus): T[] {
  return items.map((item) => (item.id === id ? { ...item, status: to, allowed_next: [] } : item));
}

/** The board with one item replaced by the server's copy (fields it does not carry kept). */
export function replaceItem<T extends { id: string }>(items: readonly T[], updated: Partial<T> & { id: string }): T[] {
  return items.map((item) => (item.id === updated.id ? { ...item, ...updated } : item));
}

// --------------------------------------------------------------------------- reconciling moves

/** The moves in flight: card id → the Status it is optimistically shown in. */
export type PendingMoves = ReadonlyMap<string, ApplicationStatus>;

/**
 * A freshly fetched board with every move still in flight re-applied on top (its optimistic
 * Status, `allowed_next` emptied), so a reload that lands mid-move never snaps a card back.
 */
export function withPendingMoves<T extends BoardItem>(fetched: readonly T[], pending: PendingMoves): T[] {
  if (pending.size === 0) return [...fetched];
  return fetched.map((item) => {
    const to = pending.get(item.id);
    return to === undefined ? item : { ...item, status: to, allowed_next: [] };
  });
}

/** How a move's POST ended. `unknown`: a network error or a 5xx, so it may or may not have
 * happened. */
export type MoveOutcome = "moved" | "signed-out" | "conflict" | "gone" | "unknown";

export function moveOutcome(hasData: boolean, status: number | undefined): MoveOutcome {
  if (hasData) return "moved";
  if (status === 401) return "signed-out";
  if (status === 409) return "conflict";
  if (status === 404) return "gone";
  return "unknown";
}

/** What a 409 body says: the allowed next Statuses, and the current Status when it names one. */
export function conflictInfo(error: unknown): {
  current: ApplicationStatus | null;
  allowed: ApplicationStatus[];
} {
  const body = (error ?? {}) as { allowed?: unknown; current?: unknown; status?: unknown };
  const isStatus = (v: unknown): v is ApplicationStatus =>
    typeof v === "string" && (STATUSES as readonly string[]).includes(v);
  const allowed = Array.isArray(body.allowed) ? body.allowed.filter(isStatus) : [];
  const current = isStatus(body.current) ? body.current : isStatus(body.status) ? body.status : null;
  return { current, allowed };
}

/**
 * The board after a 409: the card goes back to `previous` with no moves offered
 * (`allowed_next: []`) until a reload says where it really is, since the server's state is
 * clearly not what was shown. When the 409 body names the current Status, the card goes there
 * with the server's `allowed` instead.
 */
export function applyConflict<T extends BoardItem>(
  items: readonly T[],
  id: string,
  previous: ApplicationStatus,
  error: unknown,
): T[] {
  const { current, allowed } = conflictInfo(error);
  return replaceItem(
    items,
    (current === null
      ? { id, status: previous, allowed_next: [] }
      : { id, status: current, allowed_next: allowed }) as Partial<T> & { id: string },
  );
}

/** A reload after successful moves waits this long after the last one settles (so a burst of
 * moves reloads once); after a refused or unknown move it is immediate. */
export const REFRESH_DEBOUNCE_MS = 1500;

/** When to reload after a move settles: never while another is in flight (the last one
 * decides), at once when a move failed or was refused, else after the debounce. */
export function refreshDelay(pendingCount: number, urgent: boolean): number | null {
  if (pendingCount > 0) return null;
  return urgent ? 0 : REFRESH_DEBOUNCE_MS;
}

/** Shown above the board when a reload failed (what is shown may be out of date). */
export const BOARD_STALE_MESSAGE = "Could not update your board. What you see may be out of date.";

/** The success toast: "Moved to Applied" (no full stop, as the spec words it). */
export function movedMessage(to: ApplicationStatus): string {
  return `Moved to ${statusLabel(to)}`;
}

/** "Applied", "Applied or Withdrawn", "Interview, Rejected or Withdrawn". */
export function orList(statuses: readonly ApplicationStatus[]): string {
  const labels = statuses.map(statusLabel);
  if (labels.length <= 1) return labels.join("");
  return `${labels.slice(0, -1).join(", ")} or ${labels[labels.length - 1]}`;
}

// --------------------------------------------------------------------------- announcements

/** How to drag with the keyboard (read once when a card's handle is focused). */
export const BOARD_INSTRUCTIONS =
  "To move this Application, press Space or Enter. While moving, use the left and right " +
  "arrow keys to go to a Status it can move to, Space or Enter to drop, Escape to cancel. " +
  "Or use its Move to menu.";

type Card = Pick<BoardItem, "title" | "status" | "allowed_next">;

export function announceStart(card: Card): string {
  const where = `Picked up ${card.title}, in ${statusLabel(card.status)}.`;
  return card.allowed_next.length === 0
    ? `${where} Its Status cannot change.`
    : `${where} It can move to ${orList(card.allowed_next)}.`;
}

export function announceOver(card: Card, over: string | null): string {
  if (over === null) return `${card.title} is not over a column.`;
  if (over === card.status) return `${card.title} is back over ${statusLabel(card.status)}.`;
  const label = statusLabel(over as ApplicationStatus);
  return canDrop(card, over)
    ? `${card.title} is over ${label}. Drop to move it there.`
    : `${card.title} cannot move to ${label}.`;
}

export function announceEnd(card: Card, over: string | null): string {
  if (over !== null && canDrop(card, over)) {
    return `${card.title} dropped on ${statusLabel(over as ApplicationStatus)}.`;
  }
  return `${card.title} was not moved. It stays in ${statusLabel(card.status)}.`;
}

export function announceCancel(card: Card): string {
  return `Moving ${card.title} was cancelled. It stays in ${statusLabel(card.status)}.`;
}

/** How a card was moved: dragged (pointer or keyboard, landed by DragOverlay's drop animation)
 * or chosen from its "Move to…" menu. */
export type MoveVia = "drag" | "menu";

/** Whether a moved card plays its settle animation in the new column: only after a menu move
 * (a drag already has the drop animation) and never under reduced motion. */
export function shouldSettle(via: MoveVia, reducedMotion: boolean): boolean {
  return via === "menu" && !reducedMotion;
}
