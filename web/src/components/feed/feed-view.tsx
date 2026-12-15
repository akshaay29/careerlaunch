"use client";

import { cn } from "cn";
import {
  Inbox,
  KeyRound,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Wrench,
  X,
} from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { type CSSProperties, type Ref, useCallback, useEffect, useId, useRef, useState } from "react";

import {
  type Feed,
  type FeedItem,
  type FeedLevelFilter,
  getFeed,
  getPreferences,
  getProviderKey,
  savePreferences,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { useFeedRefresh } from "@/components/feed/feed-refresh-context";
import { useReducedMotion } from "@/components/motion/use-reduced-motion";
import { ListingCard } from "@/components/listings/listing-card";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { fetchSavedState } from "@/components/tracker/saved-state";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { SkeletonList } from "@/components/ui/skeleton";
import { Slider } from "@/components/ui/slider";
import { Spinner } from "@/components/ui/spinner";
import { Switch } from "@/components/ui/switch";
import { useToast } from "@/components/ui/toast";
import { batchStaggerDelay, enterDelayStyle, scrollBehavior } from "@/lib/motion";
import {
  BELOW_THRESHOLD_LABEL,
  FEED_JOB_TYPES,
  FEED_SOURCE_GROUPS,
  FEED_SORTS,
  type FeedControls,
  type FeedSort,
  LOCATION_DEBOUNCE_MS,
  LOCATION_MAX_CHARS,
  SHOW_BELOW_LABEL,
  THRESHOLD_SAVE_DEBOUNCE_MS,
  THRESHOLD_STEP,
  appendFeedPage,
  barLevel,
  clampThreshold,
  cleanLocation,
  clearFilters,
  controlsFromSearch,
  emptyFeedSummary,
  feedChanged,
  feedEmptyMessage,
  feedHref,
  feedNotice,
  feedQuery,
  feedSearch,
  hasActiveFilters,
  hiddenNotice,
  isFiltered,
  levelsNarrow,
  lowerThresholdLabel,
  SHOW_ALL_LEVELS_LABEL,
  showAllLevels,
  toggleSource,
  toggleType,
} from "@/lib/feed";
import {
  EXPERIENCE_CHOICES,
  EXPERIENCE_LABEL,
  type ExperienceChoice,
  HIDE_UNSTATED_LABEL,
  batchToggleLabel,
  levelFilterActive,
} from "@/lib/levels";
import { SETTINGS_PREFERENCES_PATH, thresholdPayload } from "@/lib/preferences";
import {
  APIFY_BANNER_DISMISSED_KEY,
  APIFY_BANNER_MESSAGE,
  CONNECT_APIFY_TITLE,
  SETTINGS_PROVIDER_KEY_PATH,
  showApifyBanner,
} from "@/lib/provider-key";
import { SETTINGS_SKILLS_PATH } from "@/lib/skill-profile";

type Loaded = {
  kind: "ok";
  state: Feed["state"];
  threshold: number;
  hiddenBelow: boolean;
  hiddenCount: number;
  hiddenCapped: boolean;
  items: FeedItem[];
  next: string | null;
  /** The experience and batch filters the API applied (Preferences plus overrides). */
  level: FeedLevelFilter;
};

type Load =
  | { kind: "loading" }
  | Loaded
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchFeed(controls: FeedControls, cursor?: string): Promise<Load> {
  try {
    const { data, response } = await getFeed({ query: feedQuery(controls, cursor) });
    if (data) {
      return {
        kind: "ok",
        state: data.state,
        threshold: data.threshold,
        hiddenBelow: data.hidden_below_threshold,
        hiddenCount: data.hidden_below_threshold_count,
        hiddenCapped: data.hidden_below_threshold_capped,
        items: data.items,
        next: data.next_cursor,
        level: data.level_filter,
      };
    }
    if (response?.status === 401) return { kind: "signed-out" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

type ThresholdSave = { kind: "saved" } | { kind: "signed-out" } | { kind: "failed" };

/** Saves a new threshold: the full Preferences body (every field is required) with it changed;
 * before the first save, the Preferences form's first values with it. */
async function saveThreshold(threshold: number): Promise<ThresholdSave> {
  try {
    const current = await getPreferences();
    if (current.response?.status === 401) return { kind: "signed-out" };
    if (!current.data) return { kind: "failed" };
    const saved = await savePreferences({ body: thresholdPayload(current.data, threshold) });
    if (saved.response?.status === 401) return { kind: "signed-out" };
    return saved.data ? { kind: "saved" } : { kind: "failed" };
  } catch {
    return { kind: "failed" };
  }
}

function readDismissed(): boolean {
  try {
    return window.sessionStorage.getItem(APIFY_BANNER_DISMISSED_KEY) === "1";
  } catch {
    return false;
  }
}

/** "Connect Apify" for a Student without a key; dismissible for this browser session. */
function ApifyBanner() {
  const [hasKey, setHasKey] = useState<boolean | null>(null);
  const [dismissed, setDismissed] = useState(true);

  useEffect(() => {
    let active = true;
    // sessionStorage is only readable in the browser, after hydration.
    const wasDismissed = readDismissed();
    getProviderKey()
      .then(({ data }) => {
        if (!active) return;
        setDismissed(wasDismissed);
        setHasKey(data ? data.has_key : null);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, []);

  if (!showApifyBanner(hasKey, dismissed)) return null;
  return (
    <Alert variant="info" icon={false} data-testid="feed-apify-banner">
      <AlertDescription className="flex w-full flex-wrap items-center justify-between gap-3">
        <p className="flex items-center gap-2 text-foreground">
          <KeyRound className="size-4 shrink-0 text-info" aria-hidden="true" />
          {APIFY_BANNER_MESSAGE}
        </p>
        <span className="flex items-center gap-1">
          <Button asChild size="sm">
            <Link href={SETTINGS_PROVIDER_KEY_PATH} data-testid="feed-apify-connect">
              {CONNECT_APIFY_TITLE}
            </Link>
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="icon"
            aria-label="Dismiss"
            onClick={() => {
              try {
                window.sessionStorage.setItem(APIFY_BANNER_DISMISSED_KEY, "1");
              } catch {
                // Storage unavailable: hide it for this page view only.
              }
              setDismissed(true);
            }}
          >
            <X aria-hidden="true" />
          </Button>
        </span>
      </AlertDescription>
    </Alert>
  );
}

/** The score badge with "Why this score" and, when it applies, a muted "Below your
 * threshold" label. */
function ScoreBadge({ item }: { item: FeedItem }) {
  return (
    <MatchScoreBadge listingId={item.id} score={item.score}>
      {item.below_threshold ? (
        <span className="text-xs text-muted-foreground italic">{BELOW_THRESHOLD_LABEL}</span>
      ) : null}
    </MatchScoreBadge>
  );
}

/** The neutral finish-setup prompt (no urgency). */
function SetupPrompt({ message }: { message: string }) {
  return (
    <EmptyState
      icon={Wrench}
      title="Finish setting up"
      description={message}
      data-testid="feed-setup-needed"
      action={
        <ul className="flex flex-wrap justify-center gap-2">
          <li>
            <Button asChild variant="outline" size="sm">
              <Link href={SETTINGS_SKILLS_PATH}>
                <Sparkles aria-hidden="true" />
                Skill Profile
              </Link>
            </Button>
          </li>
          <li>
            <Button asChild variant="outline" size="sm">
              <Link href={SETTINGS_PREFERENCES_PATH}>
                <SlidersHorizontal aria-hidden="true" />
                Preferences
              </Link>
            </Button>
          </li>
        </ul>
      }
    />
  );
}

/**
 * The threshold slider (0-100, step 5) and the "Show below my threshold" switch. The slider
 * saves once it rests (after pointer up or the last key press), not while dragging; it stays
 * usable (and focusable, e.g. by "Lower threshold") while a save runs.
 */
function ThresholdBar({
  threshold,
  saving,
  showBelow,
  highlight,
  thumbRef,
  onDrag,
  onCommit,
  onShowBelow,
}: {
  threshold: number;
  saving: boolean;
  showBelow: boolean;
  /** Briefly ringed after "Lower your threshold" scrolled it into view. */
  highlight: boolean;
  thumbRef: Ref<HTMLSpanElement>;
  onDrag: (value: number) => void;
  onCommit: (value: number) => void;
  onShowBelow: (on: boolean) => void;
}) {
  const sliderLabelId = useId();
  const switchId = useId();
  return (
    <div
      className={cn(
        "flex flex-col gap-4 rounded-xl border bg-card px-4 py-4 shadow-xs transition-shadow sm:flex-row sm:items-center sm:justify-between sm:gap-6",
        highlight && "ring-3 ring-primary/40",
      )}
      data-highlight={highlight ? "true" : undefined}
      data-testid="feed-threshold-bar"
    >
      <div className="flex min-w-0 flex-1 flex-col gap-2.5">
        <div className="flex items-center justify-between gap-3 text-sm">
          <span id={sliderLabelId} className="font-medium">
            Match Score threshold
          </span>
          <span className="inline-flex items-center gap-1.5 text-muted-foreground">
            {saving ? <Spinner /> : null}
            <span className="font-semibold text-foreground tabular-nums" data-testid="feed-threshold">
              {threshold}
            </span>
            <span aria-hidden="true">/ 100</span>
          </span>
        </div>
        <Slider
          min={0}
          max={100}
          step={THRESHOLD_STEP}
          value={[threshold]}
          onValueChange={(values) => onDrag(clampThreshold(values[0] ?? threshold))}
          onValueCommit={(values) => onCommit(clampThreshold(values[0] ?? threshold))}
          thumbRef={thumbRef}
          thumbProps={{ "aria-labelledby": sliderLabelId, "aria-valuetext": `${threshold} out of 100` }}
          data-testid="feed-threshold-slider"
        />
      </div>
      <div className="flex items-center gap-2.5 sm:border-l sm:pl-6">
        <Switch
          id={switchId}
          checked={showBelow}
          onCheckedChange={onShowBelow}
          data-testid="feed-below-toggle"
        />
        <label htmlFor={switchId} className="cursor-pointer text-sm font-medium">
          {SHOW_BELOW_LABEL}
        </label>
      </div>
    </div>
  );
}

/**
 * Job type chips, a Remote switch, a location box (searched 400 ms after typing stops), the
 * sort and "Clear filters". Every change goes through `onChange` (the URL).
 */
function FilterBar({
  controls,
  level,
  onChange,
}: {
  controls: FeedControls;
  /** The level filters the API applied (null before a response): the bar's defaults. */
  level: FeedLevelFilter | null;
  onChange: (next: FeedControls) => void;
}) {
  const locationId = useId();
  const remoteId = useId();
  const sortId = useId();
  const experienceId = useId();
  const unstatedId = useId();
  const batchId = useId();
  const shownLevel = barLevel(controls, level);
  const batchLabel = batchToggleLabel(shownLevel.batchYear);
  // What the Student typed in the location box (null: show the URL's location). Only typing
  // starts the debounce, so Clear filters or back/forward never re-send an old value.
  const [draft, setDraft] = useState<string | null>(null);
  // The last location the box sent, and the URL's location seen at the last render: a URL
  // change that did not come from typing here (back/forward) drops the draft.
  const [sent, setSent] = useState<string | null>(null);
  const [seen, setSeen] = useState(controls.location);
  if (controls.location !== seen) {
    setSeen(controls.location);
    const fromHere = controls.location === sent || controls.location === cleanLocation(draft ?? "");
    if (draft !== null && !fromHere) setDraft(null);
  }
  const text = draft ?? controls.location;

  // The pending debounce: a change from another control sends the typed location at once.
  const timer = useRef<number | null>(null);

  /** A change from the bar; a location still being typed goes with it (and is not re-sent). */
  function emit(next: FeedControls) {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    if (draft === null) {
      onChange(next);
      return;
    }
    const location = cleanLocation(draft);
    setSent(location);
    onChange({ ...next, location });
  }

  // The latest onChange/controls, read when the debounce fires.
  const latest = useRef({ controls, onChange });
  useEffect(() => {
    latest.current = { controls, onChange };
  });
  useEffect(() => {
    if (draft === null) return;
    const value = cleanLocation(draft);
    if (value === controls.location) return;
    const id = window.setTimeout(() => {
      timer.current = null;
      setSent(value);
      latest.current.onChange({ ...latest.current.controls, location: value });
    }, LOCATION_DEBOUNCE_MS);
    timer.current = id;
    return () => {
      window.clearTimeout(id);
      if (timer.current === id) timer.current = null;
    };
  }, [draft, controls.location]);

  const active = hasActiveFilters(controls);
  return (
    <div
      className="flex flex-col gap-3 rounded-xl border bg-card px-4 py-3 shadow-xs lg:flex-row lg:flex-wrap lg:items-end"
      role="group"
      aria-label="Filter and sort"
      data-testid="feed-filters"
    >
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-medium text-muted-foreground">Job type</span>
        <div className="flex flex-wrap gap-2">
          {FEED_JOB_TYPES.map(({ value, label }) => {
            const on = controls.types.includes(value);
            return (
              <Button
                key={value}
                type="button"
                size="sm"
                variant={on ? "secondary" : "outline"}
                aria-pressed={on}
                className={cn("rounded-full", on && "border border-primary/40 text-accent-foreground")}
                onClick={() => emit(toggleType(controls, value))}
                data-testid={`feed-type-${value}`}
              >
                {label}
              </Button>
            );
          })}
        </div>
      </div>
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-medium text-muted-foreground">Source</span>
        <div className="flex flex-wrap gap-2">
          {FEED_SOURCE_GROUPS.map(({ value, label }) => {
            const on = controls.sources.includes(value);
            return (
              <Button
                key={value}
                type="button"
                size="sm"
                variant={on ? "secondary" : "outline"}
                aria-pressed={on}
                className={cn("rounded-full", on && "border border-primary/40 text-accent-foreground")}
                onClick={() => emit(toggleSource(controls, value))}
                data-testid={`feed-source-${value}`}
              >
                {label}
              </Button>
            );
          })}
        </div>
      </div>
      <div className="flex items-center gap-2 lg:h-8">
        <Switch
          id={remoteId}
          checked={controls.remote}
          onCheckedChange={(on) => emit({ ...controls, remote: on })}
          data-testid="feed-remote"
        />
        <label htmlFor={remoteId} className="cursor-pointer text-sm font-medium">
          Remote
        </label>
      </div>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5 lg:max-w-60">
        <label htmlFor={locationId} className="text-xs font-medium text-muted-foreground">
          Location
        </label>
        <Input
          id={locationId}
          type="search"
          value={text}
          maxLength={LOCATION_MAX_CHARS}
          placeholder="e.g. Bengaluru"
          autoComplete="off"
          onChange={(e) => setDraft(e.target.value)}
          className="h-8"
          data-testid="feed-location"
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={sortId} className="text-xs font-medium text-muted-foreground">
          Sort
        </label>
        <Select
          id={sortId}
          value={controls.sort}
          onChange={(e) => emit({ ...controls, sort: e.target.value as FeedSort })}
          className="h-8"
          data-testid="feed-sort"
        >
          {FEED_SORTS.map(({ value, label }) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={experienceId} className="text-xs font-medium text-muted-foreground">
          {EXPERIENCE_LABEL}
        </label>
        <Select
          id={experienceId}
          value={shownLevel.experience}
          onChange={(e) => emit({ ...controls, experience: e.target.value as ExperienceChoice })}
          className="h-8"
          data-testid="feed-experience"
        >
          {EXPERIENCE_CHOICES.map(({ value, label }) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </Select>
      </div>
      <div className="flex items-center gap-2 lg:h-8">
        <Switch
          id={unstatedId}
          checked={shownLevel.hideUnstated}
          onCheckedChange={(on) => emit({ ...controls, unstated: on ? "hide" : "show" })}
          data-testid="feed-hide-unstated"
        />
        <label htmlFor={unstatedId} className="cursor-pointer text-sm font-medium">
          {HIDE_UNSTATED_LABEL}
        </label>
      </div>
      {batchLabel ? (
        <div className="flex items-center gap-2 lg:h-8">
          <Switch
            id={batchId}
            checked={shownLevel.batch}
            onCheckedChange={(on) => emit({ ...controls, batch: on ? "on" : "off" })}
            data-testid="feed-batch"
          />
          <label htmlFor={batchId} className="cursor-pointer text-sm font-medium">
            {batchLabel}
          </label>
        </div>
      ) : null}
      {levelsNarrow(controls, level) ? (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => emit(showAllLevels(controls))}
          data-testid="feed-show-all-levels"
        >
          {SHOW_ALL_LEVELS_LABEL}
        </Button>
      ) : null}
      {active ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          onClick={() => {
            setDraft(null);
            onChange(clearFilters(controls));
          }}
          data-testid="feed-clear-filters"
        >
          <X aria-hidden="true" />
          Clear filters
        </Button>
      ) : null}
    </div>
  );
}

/**
 * My Listings ranked by Match Score, best first, with the threshold slider, filters and sort.
 * `controls` come from the URL (/feed reads them); a change is a client-side navigation
 * (`router.replace`), after which the feed refetches from the first page.
 */
export function FeedView({ controls }: { controls: FeedControls }) {
  const router = useRouter();
  const { toast } = useToast();
  // The controls as a stable string: the fetch effect depends on it, not on the object.
  const search = feedSearch(controls);
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  // The level filter of the last response: a failed load still shows what was applied.
  const [lastLevel, setLastLevel] = useState<FeedLevelFilter | null>(null);
  if (load.kind === "ok" && load.level !== lastLevel) setLastLevel(load.level);
  // The controls the shown results are for: when they differ from the URL's, a first-page
  // fetch is running while the previous results stay on screen.
  const [loadedFor, setLoadedFor] = useState<string | null>(null);
  // A first-page fetch that failed while results were shown: they stay, with an inline error
  // for the controls (`query`) it was for.
  const [refreshError, setRefreshError] = useState<{ query: string; message: string } | null>(
    null,
  );
  const failed = refreshError !== null && refreshError.query === search ? refreshError : null;
  // The shown results are for other controls than the URL's (fetching them, or that failed).
  const stale = loadedFor !== null && loadedFor !== search;
  const refreshing = stale && failed === null;
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // Where the last Load more's items start (they stagger in from there); Infinity: none yet.
  const [appendedFrom, setAppendedFrom] = useState(Number.POSITIVE_INFINITY);
  // The slider's value while dragging or saving (null: the feed's threshold).
  const [sliderValue, setSliderValue] = useState<number | null>(null);
  const [savingThreshold, setSavingThreshold] = useState(false);
  // {listing_id: application_id} of the shown Listings the Student has saved.
  const [saved, setSaved] = useState<Record<string, string>>({});
  const thumbRef = useRef<HTMLSpanElement>(null);
  const reducedMotion = useReducedMotion();
  const [highlightThreshold, setHighlightThreshold] = useState(false);
  const highlightTimer = useRef<number | null>(null);
  useEffect(
    () => () => {
      if (highlightTimer.current !== null) window.clearTimeout(highlightTimer.current);
    },
    [],
  );
  /** "Lower your threshold": the slider scrolled into view (centred), focused, briefly ringed. */
  function revealThreshold() {
    const thumb = thumbRef.current;
    if (!thumb) return;
    thumb.scrollIntoView({ block: "center", behavior: scrollBehavior(reducedMotion) });
    thumb.focus({ preventScroll: true });
    setHighlightThreshold(true);
    if (highlightTimer.current !== null) window.clearTimeout(highlightTimer.current);
    highlightTimer.current = window.setTimeout(() => setHighlightThreshold(false), 1500);
  }
  // Async work finishes after an await: never set state once unmounted.
  const mounted = useRef(true);
  // Bumped on every first-page fetch: a response (or saved-state lookup) of an older one is
  // dropped.
  const generation = useRef(0);
  // The URL's latest controls: work that finishes after an await (a threshold save, Try again)
  // refetches these, not the ones it started with, so it never undoes a newer navigation.
  const latestSearch = useRef(search);
  useEffect(() => {
    latestSearch.current = search;
  }, [search]);
  // What is shown, for a response that arrives later (a failed refresh keeps it).
  const shown = useRef<Load>(load);
  useEffect(() => {
    shown.current = load;
  }, [load]);
  // The threshold slider's saves (see commitThreshold): the committed value not yet saved,
  // the debounce timer, whether a save (and its refetch) is in flight, and the threshold the
  // server has as far as this page knows.
  const pendingThreshold = useRef<number | null>(null);
  const thresholdTimer = useRef<number | null>(null);
  const thresholdSaving = useRef(false);
  const feedThreshold = useRef<number | null>(null);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      if (thresholdTimer.current !== null) window.clearTimeout(thresholdTimer.current);
    };
  }, []);

  /** Looks up which Listings of a loaded page are saved (after the page is shown). A full
   * load (`fresh`) replaces the map; Load more adds to it. */
  const lookupSaved = useCallback((items: FeedItem[], fresh: boolean) => {
    if (fresh) setSaved({});
    const mine = generation.current;
    if (items.length === 0) return;
    void fetchSavedState(items.map((item) => item.id)).then((found) => {
      if (!mounted.current || generation.current !== mine) return;
      setSaved((prev) => (fresh ? found : { ...prev, ...found }));
    });
  }, []);

  /** Shows a first page fetched for `query` (a {@link feedSearch} string), unless a newer
   * first-page fetch started meanwhile. */
  const showFirst = useCallback(
    (next: Load, query: string, mine: number) => {
      if (!mounted.current || generation.current !== mine) return;
      setBusy(false);
      setMessage(null);
      if (next.kind === "error" && shown.current.kind === "ok") {
        // A refresh (filters, sort, threshold) failed: keep the results and the controls.
        setRefreshError({ query, message: next.message });
        return;
      }
      setRefreshError(null);
      setLoadedFor(query);
      setAppendedFrom(Number.POSITIVE_INFINITY);
      setLoad(next);
      if (next.kind === "ok") {
        feedThreshold.current = next.threshold;
        lookupSaved(next.items, true);
      }
    },
    [lookupSaved],
  );

  /** Fetches the first page for `query`, keeping what is shown meanwhile. */
  const fetchFirst = useCallback(
    (query: string): Promise<void> => {
      generation.current += 1;
      const mine = generation.current;
      return fetchFeed(controlsFromSearch(query)).then((next) => showFirst(next, query, mine));
    },
    [showFirst],
  );

  useEffect(() => {
    generation.current += 1;
    const mine = generation.current;
    fetchFeed(controlsFromSearch(search)).then((next) => showFirst(next, search, mine));
  }, [search, showFirst]);

  // "Refresh now" collected new Listings: reload the first page (what is shown stays meanwhile).
  const { token: reloadToken } = useFeedRefresh();
  useEffect(() => {
    if (reloadToken === 0) return;
    void fetchFirst(latestSearch.current);
  }, [reloadToken, fetchFirst]);

  function navigate(next: FeedControls) {
    router.replace(feedHref(next), { scroll: false });
  }

  /** Reloads the first page (Try again, Refresh, or a feed that changed under Load more). */
  async function reload() {
    setBusy(true);
    setMessage(null);
    await fetchFirst(latestSearch.current);
  }

  async function loadMore(cursor: string) {
    setBusy(true);
    setMessage(null);
    const mine = generation.current;
    const next = await fetchFeed(controls, cursor);
    if (!mounted.current || generation.current !== mine) return;
    if (next.kind === "ok" && load.kind === "ok" && feedChanged(load, next)) {
      // The feed changed (e.g. scores became ready, or the threshold moved): start over.
      await reload();
      return;
    }
    setBusy(false);
    if (next.kind === "ok") {
      lookupSaved(next.items, false);
      if (load.kind === "ok") setAppendedFrom(load.items.length);
      setLoad((prev) => (prev.kind === "ok" ? appendFeedPage(prev, next) : next));
    } else if (next.kind === "signed-out") {
      setLoad(next);
    } else {
      setMessage("Could not load more Listings. Try again.");
    }
  }

  /** A slider commit (pointer up, or each arrow key): saved once the slider has rested for
   * {@link THRESHOLD_SAVE_DEBOUNCE_MS}, the latest value winning. */
  function commitThreshold(value: number) {
    setSliderValue(value); // optimistic
    pendingThreshold.current = value;
    if (thresholdTimer.current !== null) window.clearTimeout(thresholdTimer.current);
    thresholdTimer.current = window.setTimeout(() => {
      thresholdTimer.current = null;
      void flushThreshold();
    }, THRESHOLD_SAVE_DEBOUNCE_MS);
  }

  /** The slider shows the feed's threshold again (the new one, or the old on failure). */
  function settleThreshold() {
    setSliderValue(null);
    setSavingThreshold(false);
  }

  /** Saves the pending threshold, then refetches. A value committed during a save is saved
   * after it. */
  async function flushThreshold() {
    if (thresholdSaving.current) return; // saved when the one in flight finishes
    const value = pendingThreshold.current;
    pendingThreshold.current = null;
    if (value === null) return;
    if (value === feedThreshold.current) {
      settleThreshold();
      return;
    }
    thresholdSaving.current = true;
    setSavingThreshold(true);
    const result = await saveThreshold(value);
    if (!mounted.current) return;
    if (result.kind === "saved") {
      feedThreshold.current = value;
      // With a newer value waiting, its save refetches instead.
      if (pendingThreshold.current === null) {
        toast(`Threshold set to ${value}.`);
        await fetchFirst(latestSearch.current);
        if (!mounted.current) return;
      }
    } else if (result.kind === "signed-out") {
      pendingThreshold.current = null;
      if (thresholdTimer.current !== null) window.clearTimeout(thresholdTimer.current);
      thresholdTimer.current = null;
      setLoad({ kind: "signed-out" });
    } else {
      toast("Could not save your threshold. Try again.", "error");
    }
    thresholdSaving.current = false;
    if (thresholdTimer.current !== null) return; // a newer value is still settling
    if (pendingThreshold.current !== null) void flushThreshold();
    else settleThreshold();
  }

  if (load.kind === "loading") {
    return <SkeletonList label="Loading your feed…" />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          <p>
            Your session has ended.{" "}
            <LogInAgainLink />
          </p>
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "error") {
    const alert = (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-col items-start gap-3">
          <p role="alert" className="text-destructive">
            Could not load your feed ({load.message}).
          </p>
          <Button type="button" variant="outline" size="sm" disabled={busy} onClick={reload}>
            {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
            {busy ? "Loading…" : "Try again"}
          </Button>
        </AlertDescription>
      </Alert>
    );
    // With filters set (here or by Preferences), they stay visible and clearable, with the
    // level filter last applied: they may be why it failed.
    if (!hasActiveFilters(controls) && !levelFilterActive(lastLevel)) return alert;
    return (
      <div className="flex flex-col gap-5">
        <FilterBar controls={controls} level={lastLevel} onChange={navigate} />
        {alert}
      </div>
    );
  }

  const { state, threshold, hiddenBelow, hiddenCount, hiddenCapped, items, next, level } = load;
  if (state === "setup_needed") {
    return (
      <div className="flex flex-col gap-5">
        <ApifyBanner />
        <SetupPrompt message={feedEmptyMessage(state, hiddenBelow)} />
      </div>
    );
  }
  const notice = feedNotice(state);
  const shownThreshold = sliderValue ?? threshold;
  const filtered = isFiltered(controls, level);
  const empty = emptyFeedSummary(controls, level, { threshold, hiddenBelow, state });
  return (
    <div className="flex flex-col gap-5" data-testid="feed">
      <ApifyBanner />
      <ThresholdBar
        threshold={shownThreshold}
        saving={savingThreshold}
        showBelow={controls.showBelow}
        highlight={highlightThreshold}
        thumbRef={thumbRef}
        onDrag={setSliderValue}
        onCommit={commitThreshold}
        onShowBelow={(on) => navigate({ ...controls, showBelow: on })}
      />
      <FilterBar controls={controls} level={level} onChange={navigate} />
      {failed ? (
        <Alert variant="destructive" data-testid="feed-refresh-error">
          <AlertDescription className="flex w-full flex-wrap items-center justify-between gap-3">
            <p role="alert" className="text-destructive">
              Could not update your feed ({failed.message}). Showing the earlier results.
            </p>
            <Button type="button" variant="outline" size="sm" disabled={busy} onClick={reload}>
              {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
              {busy ? "Loading…" : "Try again"}
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      {/* An empty feed offers the same ways out in its empty state: one set of buttons. */}
      {hiddenCount > 0 && !controls.showBelow && items.length > 0 ? (
        <Alert variant="warning" data-testid="feed-hidden-notice">
          <AlertDescription className="flex w-full flex-wrap items-center justify-between gap-3">
            <p role="status" className="font-medium text-foreground">
              {hiddenNotice(hiddenCount, threshold, { capped: hiddenCapped, filtered })}
            </p>
            <span className="flex flex-wrap gap-2">
              <Button
                type="button"
                size="sm"
                onClick={() => navigate({ ...controls, showBelow: true })}
                data-testid="feed-show-hidden"
              >
                Show them
              </Button>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={revealThreshold}
                data-testid="feed-lower-threshold"
              >
                Lower threshold
              </Button>
            </span>
          </AlertDescription>
        </Alert>
      ) : null}
      {notice ? (
        <Alert variant="info" data-testid="feed-provisional">
          <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
            <p role="status" className="text-foreground">
              {notice}
            </p>
            <Button type="button" variant="outline" size="sm" disabled={busy} onClick={reload}>
              {busy ? <Spinner /> : <RefreshCw aria-hidden="true" />}
              {busy ? "Refreshing…" : "Refresh"}
            </Button>
          </AlertDescription>
        </Alert>
      ) : null}
      <div
        aria-busy={refreshing}
        className={cn("flex flex-col gap-5 transition-opacity", stale && "opacity-60")}
      >
        {items.length === 0 ? (
          <EmptyState
            icon={Inbox}
            role="status"
            data-testid="feed-empty"
            description={empty.message}
            action={
              empty.showAllLevels ||
              empty.clearFilters ||
              empty.showBelow ||
              empty.lowerThreshold ? (
                <>
                  {empty.showAllLevels ? (
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => navigate(showAllLevels(controls))}
                      data-testid="feed-empty-show-all-levels"
                    >
                      {SHOW_ALL_LEVELS_LABEL}
                    </Button>
                  ) : null}
                  {empty.showBelow ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => navigate({ ...controls, showBelow: true })}
                      data-testid="feed-empty-show-below"
                    >
                      {SHOW_BELOW_LABEL}
                    </Button>
                  ) : null}
                  {empty.lowerThreshold ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={revealThreshold}
                      data-testid="feed-empty-lower-threshold"
                    >
                      {lowerThresholdLabel(threshold)}
                    </Button>
                  ) : null}
                  {empty.clearFilters ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => navigate(clearFilters(controls))}
                      data-testid="feed-empty-clear-filters"
                    >
                      Clear filters
                    </Button>
                  ) : null}
                </>
              ) : undefined
            }
          />
        ) : (
          // Keyed by the controls these results are for: new results stagger in again; a
          // reload for the same controls only animates the cards it adds.
          <ul key={loadedFor ?? "feed"} className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            {items.map((item, index) => (
              <li
                key={item.id}
                className="min-w-0 animate-enter"
                style={enterDelayStyle(batchStaggerDelay(index, appendedFrom)) as CSSProperties}
              >
                <ListingCard
                  listing={item}
                  badge={<ScoreBadge item={item} />}
                  applicationId={saved[item.id] ?? null}
                />
              </li>
            ))}
          </ul>
        )}
      </div>
      {message ? (
        <Alert variant="destructive" className="py-2.5">
          <AlertDescription>
            <p role="alert" className="text-destructive">
              {message}
            </p>
          </AlertDescription>
        </Alert>
      ) : null}
      {next ? (
        <div className="flex justify-center">
          <Button
            type="button"
            variant="outline"
            disabled={busy || stale}
            onClick={() => loadMore(next)}
          >
            {busy ? <Spinner /> : null}
            {busy ? "Loading…" : "Load more"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
