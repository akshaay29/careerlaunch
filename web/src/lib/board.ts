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
