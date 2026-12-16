"use client";

import { CalendarClock, CalendarPlus, Columns3, Inbox, List, Search, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";

import {
  type TrackerItemOut,
  type UpcomingDeadlineOut,
  listApplications,
  listUpcomingDeadlines,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Skeleton, SkeletonList } from "@/components/ui/skeleton";
import { Spinner } from "@/components/ui/spinner";
import {
  BOARD_STATUS_FILTER_NOTE,
  type TrackerViewMode,
  VIEW_STORAGE_KEY,
  filtersForView,
  resolveView,
  trackerViewHref,
} from "@/lib/board";
import { ADDED_BY_YOU, formatDate } from "@/lib/listings";
import {
  type ApplicationStatus,
  type DateBy,
  type TrackerFilters,
  DEADLINE_DAYS,
  EMPTY_FILTERS,
  MIN_APPLIED_ON,
  NOT_IN_POOL_LABEL,
  NO_DEADLINES_MESSAGE,
  STATUSES,
  applicationCount,
  daysLeftText,
  deadlineKindLabel,
  filtersError,
  mergeTrackerPages,
  normalizeFilters,
  personalDatesLine,
  serializeTrackerFilters,
  statusLabel,
  trackerEmptyMessage,
  trackerPath,
  trackerQuery,
} from "@/lib/tracker";

import { PersonalDates } from "./personal-dates";
import { StatusBadge } from "./status-badge";
import { TrackerBoard } from "./tracker-board";

function SignedOut() {
  return (
    <Alert variant="warning">
      <AlertDescription className="text-foreground">
        Your session has ended.{" "}
        <LogInAgainLink />
      </AlertDescription>
    </Alert>
  );
}

function StatusChip({ status }: { status: TrackerItemOut["status"] }) {
  return <StatusBadge status={status} data-testid="status-chip" />;
}

// --------------------------------------------------------------------------- upcoming deadlines

type DeadlinesLoad =
  | { kind: "loading" }
  | { kind: "ok"; items: UpcomingDeadlineOut[] }
  | { kind: "signed-out" }
  | { kind: "error" };

async function fetchDeadlines(): Promise<DeadlinesLoad> {
  try {
    const { data, response } = await listUpcomingDeadlines({ query: { days: DEADLINE_DAYS } });
    if (data) return { kind: "ok", items: data.items };
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error" };
  } catch {
    return { kind: "error" };
  }
}

/** "Upcoming deadlines": open Applications due in the next 30 days, soonest first. Fetched
 * again when `token` changes (a Status moved on the board). */
function UpcomingDeadlines({ token = 0 }: { token?: number }) {
  const [load, setLoad] = useState<DeadlinesLoad>({ kind: "loading" });

  useEffect(() => {
    let active = true;
    fetchDeadlines().then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
  }, [token]);

  let body;
  if (load.kind === "loading") {
    body = (
      <div role="status" className="flex flex-col gap-2">
        <p className="text-sm text-muted-foreground">Loading deadlines…</p>
        <Skeleton className="h-4 w-3/4" />
        <Skeleton className="h-4 w-1/2" />
      </div>
    );
  } else if (load.kind === "signed-out") {
    body = <SignedOut />;
  } else if (load.kind === "error") {
    body = (
      <Alert variant="destructive" role="alert">
        <AlertDescription className="text-destructive">
          Could not load upcoming deadlines.
        </AlertDescription>
      </Alert>
    );
  } else if (load.items.length === 0) {
    body = (
      <p className="text-sm text-muted-foreground" data-testid="deadlines-empty">
        {NO_DEADLINES_MESSAGE}
      </p>
    );
  } else {
    body = (
      <ul className="-my-1 flex flex-col divide-y">
        {load.items.map((item) => (
          <li
            key={`${item.id}-${item.kind}`}
            className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 py-2.5 text-sm"
            data-testid={`deadline-${item.kind}`}
          >
            <span className="min-w-0 break-words">
              <Link
                className="font-medium underline-offset-4 hover:text-primary hover:underline"
                href={trackerPath(item.id)}
              >
                {item.title}
              </Link>
              {item.company ? <span className="text-muted-foreground"> · {item.company}</span> : null}
            </span>
            <span className="flex items-center gap-2 text-muted-foreground tabular-nums">
              <span className="text-xs">{deadlineKindLabel(item.kind)}</span>
              {formatDate(item.deadline) ?? item.deadline}
              <Badge variant={item.days_left <= 3 ? "warning" : "muted"}>
                ({daysLeftText(item.days_left)})
              </Badge>
            </span>
          </li>
        ))}
      </ul>
    );
  }
  return (
    <Card aria-labelledby="deadlines-heading" data-testid="upcoming-deadlines" role="region">
      <CardHeader>
        <CardTitle id="deadlines-heading" className="flex items-center gap-2">
          <CalendarClock className="size-4 text-accent-foreground" aria-hidden="true" />
          Upcoming deadlines
        </CardTitle>
      </CardHeader>
      <CardContent>{body}</CardContent>
    </Card>
  );
}

// --------------------------------------------------------------------------- filters

/** Status checkboxes, company, from/to dates and "saved / applied", kept in the URL (with the
 * view). Checkboxes and the selector apply at once; the company and dates on blur or Apply. A
 * draft that cannot be applied (a range ending before it starts, an over-long company) stays
 * as typed with a message. The board has a column per Status, so it hides the checkboxes. */
function FilterBar({ filters, view }: { filters: TrackerFilters; view: TrackerViewMode }) {
  const router = useRouter();
  const ids = useId();
  const applied = serializeTrackerFilters(filters);
  // The draft follows the URL whenever the URL changes (Clear, back/forward, an apply).
  const [draft, setDraft] = useState<TrackerFilters>(filters);
  const [shown, setShown] = useState(applied);
  const [error, setError] = useState<string | null>(null);
  if (shown !== applied) {
    setShown(applied);
    setDraft(filters);
    setError(null);
  }
  // The last URL asked for: a blur followed by a click on Apply navigates once.
  const requested = useRef(applied);
  useEffect(() => {
    requested.current = applied;
  }, [applied]);

  /** The one apply path: validate the draft (with any change merged in), then navigate. */
  function apply(change: Partial<TrackerFilters> = {}) {
    const next = { ...draft, ...change };
    setDraft(next);
    const problem = filtersError(next);
    setError(problem);
    if (problem) return;
    const href = trackerViewHref(normalizeFilters(next), view);
    const search = serializeTrackerFilters(filtersForView(normalizeFilters(next), view));
    if (search === requested.current) return;
    requested.current = search;
    router.replace(href);
  }

  function toggleStatus(status: TrackerFilters["statuses"][number], checked: boolean) {
    const statuses = checked
      ? [...draft.statuses, status]
      : draft.statuses.filter((s) => s !== status);
    apply({ statuses });
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    apply();
  }

  function onClear() {
    setDraft(EMPTY_FILTERS);
    setError(null);
    requested.current = "";
    router.replace(trackerViewHref(EMPTY_FILTERS, view));
  }

  const dirty = applied !== "" || serializeTrackerFilters(draft) !== "";
  return (
    <form
      onSubmit={onSubmit}
      className="flex flex-col gap-4 rounded-xl border bg-card p-4 shadow-xs sm:p-5"
      aria-label="Filter Applications"
      data-testid="tracker-filters"
    >
      <fieldset className={view === "board" ? "hidden" : "flex flex-wrap gap-2"}>
        <legend className="mb-2 text-sm font-medium">Status</legend>
        {STATUSES.map((status) => (
          <label
            key={status}
            className="flex cursor-pointer items-center gap-2 rounded-md border bg-background px-2.5 py-1.5 text-sm transition-colors hover:bg-muted has-checked:border-primary/40 has-checked:bg-accent has-checked:text-accent-foreground"
          >
            <Checkbox
              checked={draft.statuses.includes(status)}
              onChange={(e) => toggleStatus(status, e.target.checked)}
            />
            {statusLabel(status)}
          </label>
        ))}
      </fieldset>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={`${ids}-company`} className="text-sm font-medium">
          Company
        </label>
        <div className="relative">
          <Search
            className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden="true"
          />
          <Input
            id={`${ids}-company`}
            type="search"
            value={draft.company}
            onChange={(e) => setDraft((d) => ({ ...d, company: e.target.value }))}
            onBlur={() => apply()}
            autoComplete="off"
            spellCheck={false}
            className="pl-9"
          />
        </div>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${ids}-by`} className="text-sm font-medium">
            Dates are
          </label>
          <Select
            id={`${ids}-by`}
            value={draft.dateBy}
            onChange={(e) => apply({ dateBy: e.target.value as DateBy })}
            className="w-auto"
          >
            <option value="saved">saved</option>
            <option value="applied">applied</option>
          </Select>
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${ids}-from`} className="text-sm font-medium">
            From
          </label>
          <Input
            id={`${ids}-from`}
            type="date"
            min={MIN_APPLIED_ON}
            value={draft.dateFrom}
            onChange={(e) => setDraft((d) => ({ ...d, dateFrom: e.target.value }))}
            onBlur={() => apply()}
            className="w-auto"
          />
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${ids}-to`} className="text-sm font-medium">
            To
          </label>
          <Input
            id={`${ids}-to`}
            type="date"
            min={MIN_APPLIED_ON}
            value={draft.dateTo}
            onChange={(e) => setDraft((d) => ({ ...d, dateTo: e.target.value }))}
            onBlur={() => apply()}
            className="w-auto"
          />
        </div>
        <div className="flex gap-2">
          <Button type="submit" variant="secondary">
            Apply
          </Button>
          <Button type="button" variant="ghost" onClick={onClear} disabled={!dirty}>
            <X aria-hidden="true" />
            Clear
          </Button>
        </div>
      </div>
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </form>
  );
}

// --------------------------------------------------------------------------- the list

type ListLoad =
  | { kind: "loading" }
  | { kind: "ok"; items: TrackerItemOut[]; total: number; next: string | null }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchList(filters: TrackerFilters, cursor?: string): Promise<ListLoad> {
  try {
    const { data, response } = await listApplications({ query: trackerQuery(filters, cursor) });
    if (data) {
      return { kind: "ok", items: data.items, total: data.total, next: data.next_cursor };
    }
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

function ApplicationRow({
  item,
  onDatesSaved,
}: {
  item: TrackerItemOut;
  onDatesSaved?: (updated: TrackerItemOut) => void;
}) {
  const deadline = formatDate(item.deadline);
  // spec-fresher-polish: my own deadline and follow-up date, edited inline.
  const [editing, setEditing] = useState(false);
  const mine = personalDatesLine(item, formatDate);
  return (
    <article
      className="card-lift flex items-start justify-between gap-3 rounded-xl border bg-card p-4 shadow-xs hover:border-primary/30 hover:shadow-md has-focus-visible:border-primary/30 has-focus-visible:shadow-md sm:p-5"
      data-testid={`application-${item.id}`}
    >
      <div className="flex min-w-0 flex-col gap-1.5">
        <h3 className="font-semibold tracking-tight break-words">
          <Link
            className="underline-offset-4 hover:text-primary hover:underline"
            href={trackerPath(item.id)}
          >
            {item.title}
          </Link>
        </h3>
        {item.company ? (
          <p className="text-sm text-muted-foreground break-words">{item.company}</p>
        ) : null}
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <StatusChip status={item.status} />
          {deadline ? (
            <span className="inline-flex items-center gap-1">
              <CalendarClock className="size-3.5" aria-hidden="true" />
              Apply by {deadline}
            </span>
          ) : null}
          {item.is_manual ? (
            <Badge variant="outline" data-testid="added-by-you">
              {ADDED_BY_YOU}
            </Badge>
          ) : null}
          {item.in_pool ? null : (
            <Badge variant="warning" data-testid="not-in-pool">
              {NOT_IN_POOL_LABEL}
            </Badge>
          )}
          {mine ? <span data-testid="personal-dates-line">{mine}</span> : null}
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-6 px-2 text-xs"
            aria-expanded={editing}
            onClick={() => setEditing((open) => !open)}
            data-testid="edit-dates"
          >
            <CalendarPlus aria-hidden="true" />
            {editing ? "Close" : "Dates"}
          </Button>
        </div>
        {editing ? (
          <div className="mt-2 rounded-lg border bg-muted/30 p-3">
            <PersonalDates
              application={item}
              compact
              onSaved={(updated) => {
                setEditing(false);
                onDatesSaved?.({ ...item, ...updated });
              }}
            />
          </div>
        ) : null}
      </div>
      {item.score !== null && item.listing_id ? (
        <MatchScoreBadge listingId={item.listing_id} score={item.score} />
      ) : null}
    </article>
  );
}

/** The filtered Applications with their count and "Load more". Remounted (key) per filters. */
function ApplicationList({
  filters,
  onDatesSaved,
}: {
  filters: TrackerFilters;
  onDatesSaved?: () => void;
}) {
  const [load, setLoad] = useState<ListLoad>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  useEffect(() => {
    let active = true;
    fetchList(filters).then((next) => {
      if (active) setLoad(next);
    });
    return () => {
      active = false;
    };
    // The list is keyed by the serialised filters: one fetch per mount.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function retry() {
    setBusy(true);
    const next = await fetchList(filters);
    if (!mounted.current) return;
    setBusy(false);
    setLoad(next);
  }

  async function loadMore(cursor: string) {
    setBusy(true);
    setMessage(null);
    const next = await fetchList(filters, cursor);
    if (!mounted.current) return;
    setBusy(false);
    if (next.kind === "ok") {
      setLoad((prev) =>
        prev.kind === "ok"
          ? { ...next, items: mergeTrackerPages(prev.items, next.items) }
          : next,
      );
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more Applications. Try again.");
    }
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading Applications…" />;
  }
  if (load.kind === "signed-out") return <SignedOut />;
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <p role="alert" className="text-destructive">
          Could not load your Applications ({load.message}).
        </p>
        <div>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={retry}>
            {busy ? <Spinner /> : null}
            {busy ? "Loading…" : "Try again"}
          </Button>
        </div>
      </Alert>
    );
  }

  const { items, total, next } = load;
  return (
    <div className="flex flex-col gap-3" data-testid="tracker-list">
      <p role="status" className="text-sm font-medium text-muted-foreground" data-testid="tracker-count">
        {applicationCount(total)}
      </p>
      {items.length === 0 ? (
        <EmptyState
          icon={Inbox}
          description={trackerEmptyMessage(filters)}
          data-testid="tracker-empty"
        />
      ) : (
        <ul className="flex flex-col gap-3">
          {items.map((item) => (
            <li key={item.id}>
              <ApplicationRow
                item={item}
                onDatesSaved={(updated) => {
                  setLoad((prev) =>
                    prev.kind === "ok"
                      ? {
                          ...prev,
                          items: prev.items.map((row) => (row.id === updated.id ? updated : row)),
                        }
                      : prev,
                  );
                  onDatesSaved?.();
                }}
              />
            </li>
          ))}
        </ul>
      )}
      {message ? (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      ) : null}
      {next ? (
        <div>
          <Button type="button" variant="outline" disabled={busy} onClick={() => loadMore(next)}>
            {busy ? <Spinner /> : null}
            {busy ? "Loading…" : "Load more"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}

// --------------------------------------------------------------------------- list | board

function subscribeStorage(onChange: () => void): () => void {
  window.addEventListener("storage", onChange);
  return () => window.removeEventListener("storage", onChange);
}

function readStoredView(): string | null {
  try {
    return window.localStorage.getItem(VIEW_STORAGE_KEY);
  } catch {
    return null; // storage blocked
  }
}

/** The remembered view; `undefined` while rendering on the server (unknown yet). */
function useStoredView(): string | null | undefined {
  return useSyncExternalStore(subscribeStorage, readStoredView, () => undefined);
}

function ViewToggle({
  view,
  onChange,
}: {
  view: TrackerViewMode;
  onChange: (view: TrackerViewMode) => void;
}) {
  const options: { value: TrackerViewMode; label: string; icon: typeof List }[] = [
    { value: "list", label: "List", icon: List },
    { value: "board", label: "Board", icon: Columns3 },
  ];
  return (
    <div
      role="group"
      aria-label="Tracker view"
      className="inline-flex w-fit rounded-lg border bg-card p-0.5 shadow-xs"
      data-testid="tracker-view-toggle"
    >
      {options.map(({ value, label, icon: Icon }) => (
        <Button
          key={value}
          type="button"
          size="sm"
          variant={view === value ? "secondary" : "ghost"}
          aria-pressed={view === value}
          onClick={() => onChange(value)}
          data-testid={`tracker-view-${value}`}
        >
          <Icon aria-hidden="true" />
          {label}
        </Button>
      ))}
    </div>
  );
}

/**
 * My Tracker: upcoming deadlines, the List | Board toggle, the filter bar (state in the URL)
 * and the filtered list or the board. The view comes from `?view=`, else the last one chosen
 * (localStorage), else the list. Used by /tracker. All Listing text is rendered as plain text.
 */
export function TrackerView({
  filters,
  view: urlView = null,
  column = null,
}: {
  filters: TrackerFilters;
  view?: TrackerViewMode | null;
  column?: ApplicationStatus | null;
}) {
  const router = useRouter();
  const stored = useStoredView();
  const [deadlinesToken, setDeadlinesToken] = useState(0);
  // A Status filter dropped by switching to the board (the note says why it is gone).
  const [droppedStatuses, setDroppedStatuses] = useState(false);
  const key = serializeTrackerFilters(filters) || "all";
  // Unknown until the browser can read the remembered view (no flash of the wrong one).
  const view = urlView === null && stored === undefined ? null : resolveView(urlView, stored);

  function choose(next: TrackerViewMode) {
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, next);
    } catch {
      // Storage blocked: the URL still carries the choice.
    }
    setDroppedStatuses(next === "board" && filters.statuses.length > 0);
    router.replace(trackerViewHref(filters, next));
  }

  return (
    <div className="flex flex-col gap-6">
      <UpcomingDeadlines token={deadlinesToken} />
      {view === null ? (
        <SkeletonList label="Loading your Tracker…" />
      ) : (
        <>
          <ViewToggle view={view} onChange={choose} />
          <FilterBar filters={filters} view={view} />
          {view === "board" && (droppedStatuses || filters.statuses.length > 0) ? (
            <p className="text-sm text-muted-foreground" data-testid="board-status-note">
              {BOARD_STATUS_FILTER_NOTE}
            </p>
          ) : null}
          {view === "board" ? (
            <TrackerBoard
              key={`board-${key}`}
              filters={filters}
              focusColumn={column}
              onMoved={() => setDeadlinesToken((t) => t + 1)}
            />
          ) : (
            <ApplicationList
              key={`list-${key}`}
              filters={filters}
              onDatesSaved={() => setDeadlinesToken((t) => t + 1)}
            />
          )}
        </>
      )}
    </div>
  );
}
