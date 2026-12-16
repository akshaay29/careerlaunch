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
  type FeedFacets,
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
import { NotInterestedButton } from "@/components/listings/not-interested-button";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { fetchSavedState } from "@/components/tracker/saved-state";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import {
  Sheet,
  SheetBody,
  SheetContent,
  SheetDescription,
  SheetFooter,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";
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
  type ControlsUpdate,
  type FeedControls,
  type FeedSort,
  type PendingControls,
  LOCATION_DEBOUNCE_MS,
  LOCATION_MAX_CHARS,
  QUERY_INVALID_FALLBACK,
  QUERY_MAX_CHARS,
  SHOW_BELOW_LABEL,
  THRESHOLD_SAVE_DEBOUNCE_MS,
  THRESHOLD_STEP,
  appendFeedPage,
  applyControlsUpdate,
  barLevel,
  clampThreshold,
  cleanLocation,
  cleanQuery,
  clearFilters,
  controlsFromSearch,
  emptyFeedSummary,
  facetsQuery,
  feedChanged,
  feedEmptyMessage,
  feedHref,
  feedNotice,
  feedPageQuery,
  feedSearch,
  hasActiveFilters,
  hiddenNotice,
  isFiltered,
  queryProblem,
  latestControls,
  levelsNarrow,
  lowerThresholdLabel,
  SHOW_ALL_LEVELS_LABEL,
  settlePending,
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
import {
  BATCH_REASON,
  NEW_ONLY_LABEL,
  NEW_REASON,
  REMOTE_REASON,
  STATED_REASON,
  activeFilterCount,
  batchDead,
  experienceCount,
  filtersButtonLabel,
  isDead,
  jobTypeCount,
  jobTypeReason,
  sourceGroupCount,
  sourceReason,
  withCount,
} from "@/lib/feed-facets";
import { newSinceMessage } from "@/lib/listing-age";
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
  /** spec-feed-ux: the counts per control (first page), and the "new since" baseline. */
  facets: FeedFacets | null;
  /** The counts come from a provisional scoring: hints only ("~12"), nothing disabled. */
  facetsApproximate: boolean;
  newSince: string | null;
};

type Load =
  | { kind: "loading" }
  | Loaded
  | { kind: "signed-out" }
  | { kind: "error"; message: string; field?: "q" };

// spec-feed-ux: one visit per page load (a full document load), never on a refetch (filters,
// sort, the location debounce, Back to the feed, Refresh): module state lives as long as the
// document does.
let visitRecorded = false;
// The ready feed's counts per first-page query (a `feedSearch` string) in this page load: a
// refetch of a query already counted (Back, a chip toggled off again, the location box
// returning to a value) does not ask for them again. Cleared when the scores or the threshold
// may have changed (Refresh, a threshold save, Try again).
const facetCache = new Map<string, FeedFacets>();
// Bumped whenever the counts may have changed (a hidden card, Refresh, a threshold save): a
// count request started before then neither fills the cache nor reaches the screen.
let facetEpoch = 0;

/** Forgets every cached count and outdates count requests still running. */
function resetFacets() {
  facetEpoch += 1;
  facetCache.clear();
}

/** A feed page, without counts (spec-fresher-polish: they come next, see {@link fetchFacets});
 * a first page for `query` (its `feedSearch` string) shows counts already cached. */
async function fetchFeed(controls: FeedControls, cursor?: string, query?: string): Promise<Load> {
  const first = !cursor;
  const cached = first && query !== undefined ? facetCache.get(query) : undefined;
  const recordVisit = first && !visitRecorded;
  if (recordVisit) visitRecorded = true;
  try {
    const { data, response, error } = await getFeed({
      query: feedPageQuery(controls, cursor, { recordVisit, facets: false }),
    });
    if (data) {
      const approximate = data.facets_approximate ?? false;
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
        facets: data.facets ?? cached ?? null,
        facetsApproximate: approximate,
        newSince: data.new_since ?? null,
      };
    }
    if (response?.status === 401) return { kind: "signed-out" };
    if (response?.status === 422 && controls.query) {
      // The keywords were refused: say why beside the box, keeping the cards.
      return { kind: "error", message: queryProblem(error) ?? QUERY_INVALID_FALLBACK, field: "q" };
    }
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/** The counts of a first page (a second, one-card request); cached per `query` when exact.
 * Null when they could not be read (the chips then show no counts). */
async function fetchFacets(
  controls: FeedControls,
  query: string,
): Promise<{ facets: FeedFacets; approximate: boolean } | null> {
  const epoch = facetEpoch;
  const cached = facetCache.get(query);
  if (cached) return { facets: cached, approximate: false };
  try {
    const { data } = await getFeed({ query: facetsQuery(controls) });
    // Outdated meanwhile (a hidden card, Refresh): dropped, never cached.
    if (!data?.facets || epoch !== facetEpoch) return null;
    const approximate = data.facets_approximate ?? false;
    if (!approximate) facetCache.set(query, data.facets);
    return { facets: data.facets, approximate };
  } catch {
    return null;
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

/** How a group of controls shows its counts: `hintsOnly` never disables a control (the phone
 * sheet, whose staged changes the counts do not follow; the provisional feed), `approximate`
 * marks the counts "~12" (the provisional feed). */
type CountMode = { hintsOnly: boolean; approximate: boolean };
const EXACT_COUNTS: CountMode = { hintsOnly: false, approximate: false };

/** A chip with its count; with nothing to match (and off) it is disabled with a reason
 * (`aria-disabled`, so it stays focusable and its reason is read out and shown on hover),
 * unless the counts are hints only. */
function FacetChip({
  label,
  on,
  count,
  reason,
  onToggle,
  testId,
  mode = EXACT_COUNTS,
}: {
  label: string;
  on: boolean;
  count: number | null;
  reason: string;
  onToggle: () => void;
  testId: string;
  mode?: CountMode;
}) {
  const reasonId = useId();
  const dead = !mode.hintsOnly && isDead(count, on);
  return (
    <>
      <Button
        type="button"
        size="sm"
        variant={on ? "secondary" : "outline"}
        aria-pressed={on}
        aria-disabled={dead || undefined}
        aria-describedby={dead ? reasonId : undefined}
        title={dead ? reason : undefined}
        className={cn(
          "rounded-full",
          on && "border border-primary/40 text-accent-foreground",
          dead && "cursor-not-allowed opacity-50",
        )}
        onClick={() => {
          if (!dead) onToggle();
        }}
        data-testid={testId}
        data-dead={dead || undefined}
      >
        {withCount(label, count, mode.approximate)}
      </Button>
      {dead ? (
        <span id={reasonId} className="sr-only">
          {reason}
        </span>
      ) : null}
    </>
  );
}

/** A switch with its label; with nothing to match (and off) it is disabled with a reason,
 * unless the counts are hints only. */
function FacetSwitch({
  label,
  checked,
  dead: nothing,
  reason,
  count,
  onCheckedChange,
  testId,
  className,
  mode = EXACT_COUNTS,
}: {
  label: string;
  checked: boolean;
  dead: boolean;
  reason: string;
  count?: number | null;
  onCheckedChange: (on: boolean) => void;
  testId: string;
  className?: string;
  mode?: CountMode;
}) {
  const id = useId();
  const dead = nothing && !mode.hintsOnly;
  return (
    <div className={cn("flex items-center gap-2 lg:h-8", className)} title={dead ? reason : undefined}>
      <Switch
        id={id}
        checked={checked}
        disabled={dead}
        onCheckedChange={onCheckedChange}
        data-testid={testId}
      />
      <label
        htmlFor={id}
        className={cn("text-sm font-medium", dead ? "cursor-not-allowed opacity-50" : "cursor-pointer")}
      >
        {withCount(label, checked ? null : count, mode.approximate)}
        {dead ? <span className="sr-only">. {reason}</span> : null}
      </label>
    </div>
  );
}

/** Job type and Source chips and the Remote switch, with counts. `prefix` keeps the test ids
 * of the phone sheet's copy apart ("feed-sheet-type-internship"). */
function ChipControls({
  controls,
  facets,
  onChange,
  prefix = "feed",
  mode = EXACT_COUNTS,
}: {
  controls: FeedControls;
  facets: FeedFacets | null;
  onChange: (update: ControlsUpdate) => void;
  prefix?: string;
  mode?: CountMode;
}) {
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-medium text-muted-foreground">Job type</span>
        <div className="flex flex-wrap gap-2">
          {FEED_JOB_TYPES.map(({ value, label }) => (
            <FacetChip
              key={value}
              label={label}
              on={controls.types.includes(value)}
              count={jobTypeCount(facets, value)}
              reason={jobTypeReason(value)}
              onToggle={() => onChange((current) => toggleType(current, value))}
              testId={`${prefix}-type-${value}`}
              mode={mode}
            />
          ))}
        </div>
      </div>
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-medium text-muted-foreground">Source</span>
        <div className="flex flex-wrap gap-2">
          {FEED_SOURCE_GROUPS.map(({ value, label }) => (
            <FacetChip
              key={value}
              label={label}
              on={controls.sources.includes(value)}
              count={sourceGroupCount(facets, value)}
              reason={sourceReason(value)}
              onToggle={() => onChange((current) => toggleSource(current, value))}
              testId={`${prefix}-source-${value}`}
              mode={mode}
            />
          ))}
        </div>
      </div>
      <FacetSwitch
        label="Remote"
        checked={controls.remote}
        count={facets?.remote ?? null}
        dead={isDead(facets?.remote, controls.remote)}
        reason={REMOTE_REASON}
        onCheckedChange={(on) => onChange((current) => ({ ...current, remote: on }))}
        testId={`${prefix}-remote`}
        mode={mode}
      />
    </>
  );
}

/** Experience, hide unstated, only my batch and New only, with counts. */
function LevelControls({
  controls,
  level,
  facets,
  onChange,
  prefix = "feed",
  mode = EXACT_COUNTS,
}: {
  controls: FeedControls;
  level: FeedLevelFilter | null;
  facets: FeedFacets | null;
  onChange: (update: ControlsUpdate) => void;
  prefix?: string;
  mode?: CountMode;
}) {
  const experienceId = useId();
  const shownLevel = barLevel(controls, level);
  const batchLabel = batchToggleLabel(shownLevel.batchYear);
  const hasVisit = facets !== null && facets.new !== null && facets.new !== undefined;
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <label htmlFor={experienceId} className="text-xs font-medium text-muted-foreground">
          {EXPERIENCE_LABEL}
        </label>
        <Select
          id={experienceId}
          value={shownLevel.experience}
          onChange={(e) => {
            const experience = e.target.value as ExperienceChoice;
            onChange((current) => ({ ...current, experience }));
          }}
          className="h-8"
          data-testid={`${prefix}-experience`}
        >
          {EXPERIENCE_CHOICES.map(({ value, label }) => {
            const count = experienceCount(facets, value);
            return (
              <option
                key={value}
                value={value}
                disabled={!mode.hintsOnly && isDead(count, shownLevel.experience === value)}
              >
                {withCount(label, count, mode.approximate)}
              </option>
            );
          })}
        </Select>
      </div>
      <FacetSwitch
        label={HIDE_UNSTATED_LABEL}
        checked={shownLevel.hideUnstated}
        count={facets?.stated ?? null}
        dead={isDead(facets?.stated, shownLevel.hideUnstated)}
        reason={STATED_REASON}
        onCheckedChange={(on) =>
          onChange((current) => ({ ...current, unstated: on ? "hide" : "show" }))
        }
        testId={`${prefix}-hide-unstated`}
        mode={mode}
      />
      {batchLabel ? (
        <FacetSwitch
          label={batchLabel}
          checked={shownLevel.batch}
          dead={batchDead(facets, shownLevel.batch)}
          reason={BATCH_REASON}
          onCheckedChange={(on) =>
            onChange((current) => ({ ...current, batch: on ? "on" : "off" }))
          }
          testId={`${prefix}-batch`}
          mode={mode}
        />
      ) : null}
      {hasVisit || controls.newOnly ? (
        <FacetSwitch
          label={NEW_ONLY_LABEL}
          checked={controls.newOnly}
          count={facets?.new ?? null}
          dead={isDead(facets?.new, controls.newOnly)}
          reason={NEW_REASON}
          onCheckedChange={(on) => onChange((current) => ({ ...current, newOnly: on }))}
          testId={`${prefix}-new-only`}
          mode={mode}
        />
      ) : null}
    </>
  );
}

/** The `md` breakpoint: from here up the bar shows every control and the sheet is not used. */
const MD_UP = "(min-width: 768px)";

/**
 * The phone's filter sheet (below `md`): every filter but the location and sort, staged
 * while open and written to the URL on Apply. Clear resets the staged filters; Esc, the
 * close button, a tap outside or the phone's Back discards them (opening pushes a history
 * entry, so Back closes the sheet instead of leaving the feed). Growing past `md` (rotating a
 * tablet) closes it too. The counts are for the applied filters, not the staged ones, so here
 * they are hints only: nothing is disabled. Radix Dialog traps focus, labels the sheet by its
 * title and returns focus to the "Filters (N)" button.
 */
function FiltersSheet({
  controls,
  level,
  facets,
  approximate,
  onApply,
}: {
  controls: FeedControls;
  level: FeedLevelFilter | null;
  facets: FeedFacets | null;
  approximate: boolean;
  onApply: (next: FeedControls) => void;
}) {
  const [open, setOpen] = useState(false);
  const [staged, setStaged] = useState<FeedControls>(controls);
  const count = activeFilterCount(controls, level);
  const mode: CountMode = { hintsOnly: true, approximate };
  // Our history entry is on top (pushed when the sheet opened, not yet popped).
  const pushed = useRef(false);
  // Apply waits for our entry to be popped, so the URL change lands on the feed's own entry.
  const pendingApply = useRef<FeedControls | null>(null);
  const latestApply = useRef(onApply);
  useEffect(() => {
    latestApply.current = onApply;
  });

  function openSheet() {
    setStaged(controls);
    setOpen(true);
    // Keep the router's state on the entry (Next reads it on Back).
    window.history.pushState({ ...window.history.state, feedFiltersSheet: true }, "");
    pushed.current = true;
  }

  function closeSheet(apply: FeedControls | null = null) {
    setOpen(false);
    if (pushed.current) {
      pushed.current = false;
      pendingApply.current = apply;
      window.history.back();
    } else if (apply) {
      latestApply.current(apply);
    }
  }

  useEffect(() => {
    function onPopState() {
      if (pushed.current) {
        // The phone's Back while the sheet is open: close it, discard the staged filters.
        pushed.current = false;
        setOpen(false);
        return;
      }
      const apply = pendingApply.current;
      if (apply) {
        pendingApply.current = null;
        latestApply.current(apply);
      }
    }
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  // Closed when the window grows past md (the bar then shows every control).
  const closeRef = useRef(closeSheet);
  useEffect(() => {
    closeRef.current = closeSheet;
  });
  useEffect(() => {
    if (!open) return;
    const query = window.matchMedia(MD_UP);
    if (query.matches) {
      closeRef.current();
      return;
    }
    const onChange = (event: MediaQueryListEvent) => {
      if (event.matches) closeRef.current();
    };
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, [open]);

  return (
    <Sheet
      open={open}
      onOpenChange={(next) => {
        if (next) openSheet();
        else closeSheet();
      }}
    >
      <SheetTrigger asChild>
        <Button
          type="button"
          variant={count > 0 ? "secondary" : "outline"}
          size="sm"
          className="h-8 md:hidden"
          data-testid="feed-filters-button"
        >
          <SlidersHorizontal aria-hidden="true" />
          {filtersButtonLabel(count)}
        </Button>
      </SheetTrigger>
      <SheetContent data-testid="feed-filters-sheet">
        <SheetHeader>
          <SheetTitle>Filters</SheetTitle>
          <SheetDescription>
            Counts are for your current results{approximate ? " (approximate)" : ""}. Apply to
            update the feed.
          </SheetDescription>
        </SheetHeader>
        <SheetBody className="flex flex-col gap-4">
          <ChipControls
            controls={staged}
            facets={facets}
            onChange={setStaged}
            prefix="feed-sheet"
            mode={mode}
          />
          <LevelControls
            controls={staged}
            level={level}
            facets={facets}
            onChange={setStaged}
            prefix="feed-sheet"
            mode={mode}
          />
          {levelsNarrow(staged, level) ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="self-start"
              onClick={() => setStaged(showAllLevels(staged))}
              data-testid="feed-sheet-show-all-levels"
            >
              {SHOW_ALL_LEVELS_LABEL}
            </Button>
          ) : null}
        </SheetBody>
        <SheetFooter>
          <Button
            type="button"
            variant="ghost"
            onClick={() =>
              setStaged({
                ...clearFilters(staged),
                location: staged.location,
                query: staged.query,
                sort: staged.sort,
              })
            }
            data-testid="feed-sheet-clear"
          >
            Clear
          </Button>
          <Button
            type="button"
            onClick={() => closeSheet(staged)}
            data-testid="feed-sheet-apply"
          >
            Apply
          </Button>
        </SheetFooter>
      </SheetContent>
    </Sheet>
  );
}

/**
 * A text box searched 400 ms after typing stops (the location and the keywords). Only typing
 * starts the debounce, so Clear filters or back/forward never re-send an old value; a URL
 * change that did not come from typing here drops what was typed. `flush` hands a typed value
 * to another control's change (and cancels the debounce).
 */
function useDebouncedField(
  urlValue: string,
  clean: (value: string) => string,
  send: (value: string) => void,
) {
  // What the Student typed (null: show the URL's value).
  const [draft, setDraft] = useState<string | null>(null);
  // The last value the box sent, and the URL's value seen at the last render.
  const [sent, setSent] = useState<string | null>(null);
  const [seen, setSeen] = useState(urlValue);
  if (urlValue !== seen) {
    setSeen(urlValue);
    const fromHere = urlValue === sent || urlValue === clean(draft ?? "");
    if (draft !== null && !fromHere) setDraft(null);
  }
  const timer = useRef<number | null>(null);
  const latestSend = useRef(send);
  useEffect(() => {
    latestSend.current = send;
  });
  useEffect(() => {
    if (draft === null) return;
    const value = clean(draft);
    if (value === urlValue) return;
    const id = window.setTimeout(() => {
      timer.current = null;
      setSent(value);
      latestSend.current(value);
    }, LOCATION_DEBOUNCE_MS);
    timer.current = id;
    return () => {
      window.clearTimeout(id);
      if (timer.current === id) timer.current = null;
    };
  }, [draft, urlValue, clean]);

  /** The typed value to send with another change now (null: nothing typed). */
  function flush(): string | null {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    if (draft === null) return null;
    const value = clean(draft);
    setSent(value);
    return value;
  }

  return { text: draft ?? urlValue, setDraft, flush, reset: () => setDraft(null) };
}

/**
 * The filter bar. From `md` up: every control in one bar (job type and Source chips, Remote,
 * keywords, location, sort, the level filters, "Show all levels", "Clear filters"), each chip
 * with its count. On a phone: the keyword and location boxes, "Filters (N)" (the sheet) and
 * the sort only. Every change goes through `onChange` (the URL) as a function of the latest
 * controls. The boxes are searched 400 ms after typing stops.
 */
function FilterBar({
  controls,
  level,
  facets = null,
  approximate = false,
  queryError = null,
  onChange,
}: {
  controls: FeedControls;
  /** Why the API refused the keywords (shown beside the box), or null. */
  queryError?: string | null;
  /** The level filters the API applied (null before a response): the bar's defaults. */
  level: FeedLevelFilter | null;
  /** The API's counts per control (null: no counts shown). */
  facets?: FeedFacets | null;
  /** The counts are approximate (provisional feed): hints only, nothing disabled. */
  approximate?: boolean;
  onChange: (update: ControlsUpdate) => void;
}) {
  const mode: CountMode = { hintsOnly: approximate, approximate };
  const locationId = useId();
  const queryId = useId();
  const sortId = useId();
  const location = useDebouncedField(controls.location, cleanLocation, (value) =>
    onChange((current) => ({ ...current, location: value })),
  );
  const keywords = useDebouncedField(controls.query, cleanQuery, (value) =>
    onChange((current) => ({ ...current, query: value })),
  );

  /** A change from the bar; text still being typed goes with it (and is not re-sent). */
  function emit(update: ControlsUpdate) {
    const typedLocation = location.flush();
    const typedQuery = keywords.flush();
    onChange((current) => {
      let next = applyControlsUpdate(current, update);
      if (typedLocation !== null) next = { ...next, location: typedLocation };
      if (typedQuery !== null) next = { ...next, query: typedQuery };
      return next;
    });
  }

  const active = hasActiveFilters(controls);
  return (
    <div
      className="flex flex-row flex-wrap items-end gap-2 rounded-xl border bg-card px-4 py-3 shadow-xs md:flex-col md:items-stretch md:gap-3 lg:flex-row lg:flex-wrap lg:items-end"
      role="group"
      aria-label="Filter and sort"
      data-testid="feed-filters"
    >
      {/* From md up only; on a phone these live in the Filters sheet. */}
      <div className="hidden md:contents">
        <ChipControls controls={controls} facets={facets} onChange={emit} mode={mode} />
      </div>
      <div className="flex min-w-0 flex-1 basis-full flex-col gap-1.5 sm:basis-40 md:basis-auto lg:max-w-60">
        <label htmlFor={queryId} className="text-xs font-medium text-muted-foreground">
          Keywords
        </label>
        <Input
          id={queryId}
          type="search"
          value={keywords.text}
          maxLength={QUERY_MAX_CHARS}
          placeholder="e.g. React, Flipkart"
          autoComplete="off"
          onChange={(e) => keywords.setDraft(e.target.value)}
          className="h-8"
          aria-invalid={queryError ? true : undefined}
          aria-describedby={queryError ? `${queryId}-error` : undefined}
          data-testid="feed-query"
        />
        {queryError ? (
          <p
            id={`${queryId}-error`}
            role="alert"
            className="text-xs text-destructive"
            data-testid="feed-query-error"
          >
            {queryError}
          </p>
        ) : null}
      </div>
      <div className="flex min-w-0 flex-1 basis-40 flex-col gap-1.5 md:basis-auto lg:max-w-60">
        <label htmlFor={locationId} className="text-xs font-medium text-muted-foreground">
          Location
        </label>
        <Input
          id={locationId}
          type="search"
          value={location.text}
          maxLength={LOCATION_MAX_CHARS}
          placeholder="e.g. Bengaluru"
          autoComplete="off"
          onChange={(e) => location.setDraft(e.target.value)}
          className="h-8"
          data-testid="feed-location"
        />
      </div>
      <FiltersSheet
        controls={controls}
        level={level}
        facets={facets}
        approximate={approximate}
        onApply={emit}
      />
      <div className="flex flex-col gap-1.5">
        <label htmlFor={sortId} className="text-xs font-medium text-muted-foreground">
          Sort
        </label>
        <Select
          id={sortId}
          value={controls.sort}
          onChange={(e) => {
            const sort = e.target.value as FeedSort;
            emit((current) => ({ ...current, sort }));
          }}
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
      <div className="hidden md:contents">
        <LevelControls
          controls={controls}
          level={level}
          facets={facets}
          onChange={emit}
          mode={mode}
        />
        {levelsNarrow(controls, level) ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => emit(showAllLevels)}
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
              location.reset();
              keywords.reset();
              onChange(clearFilters);
            }}
            data-testid="feed-clear-filters"
          >
            <X aria-hidden="true" />
            Clear filters
          </Button>
        ) : null}
      </div>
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
  const [refreshError, setRefreshError] = useState<{
    query: string;
    message: string;
    field?: "q";
  } | null>(null);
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
  // The page's clock for the cards' age flags (read once, so rendering stays pure).
  const [now] = useState(() => Date.now());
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
        setRefreshError({ query, message: next.message, field: next.field });
        return;
      }
      setRefreshError(null);
      setLoadedFor(query);
      setAppendedFrom(Number.POSITIVE_INFINITY);
      setLoad(next);
      if (next.kind === "ok") {
        feedThreshold.current = next.threshold;
        lookupSaved(next.items, true);
        if (next.facets === null && next.state !== "setup_needed") {
          // spec-fresher-polish: the counts load after the cards, never delaying them.
          void fetchFacets(controlsFromSearch(query), query).then((found) => {
            if (!found || !mounted.current || generation.current !== mine) return;
            setLoad((prev) =>
              prev.kind === "ok"
                ? { ...prev, facets: found.facets, facetsApproximate: found.approximate }
                : prev,
            );
          });
        }
      }
    },
    [lookupSaved],
  );

  /** Fetches the first page for `query`, keeping what is shown meanwhile. */
  const fetchFirst = useCallback(
    (query: string): Promise<void> => {
      generation.current += 1;
      const mine = generation.current;
      // Scores or the threshold may have changed: count again.
      resetFacets();
      return fetchFeed(controlsFromSearch(query), undefined, query).then((next) =>
        showFirst(next, query, mine),
      );
    },
    [showFirst],
  );

  useEffect(() => {
    generation.current += 1;
    const mine = generation.current;
    fetchFeed(controlsFromSearch(search), undefined, search).then((next) =>
      showFirst(next, search, mine),
    );
  }, [search, showFirst]);

  // "Refresh now" collected new Listings: reload the first page (what is shown stays meanwhile).
  const { token: reloadToken } = useFeedRefresh();
  useEffect(() => {
    if (reloadToken === 0) return;
    void fetchFirst(latestSearch.current);
  }, [reloadToken, fetchFirst]);

  // spec-fresher-polish: the last URL asked for, until the router shows it. A change builds
  // on it, so two quick clicks never lose one (the second would otherwise start from the URL
  // the first had not replaced yet).
  const pendingControls = useRef<PendingControls>(null);
  useEffect(() => {
    pendingControls.current = settlePending(search, pendingControls.current, Date.now());
  }, [search]);

  function navigate(update: ControlsUpdate) {
    const now = Date.now();
    const base = latestControls(search, pendingControls.current, now);
    const next = applyControlsUpdate(base, update);
    pendingControls.current = { search: feedSearch(next), at: now };
    router.replace(feedHref(next), { scroll: false });
  }

  /** "Not interested": the card leaves at once and the counts are fetched again for the
   * current controls (Undo reloads the first page). */
  function hideCard(listingId: string) {
    resetFacets();
    setLoad((prev) =>
      prev.kind === "ok"
        ? { ...prev, items: prev.items.filter((entry) => entry.id !== listingId) }
        : prev,
    );
    const query = latestSearch.current;
    const mine = generation.current;
    void fetchFacets(controlsFromSearch(query), query).then((found) => {
      if (!found || !mounted.current || generation.current !== mine) return;
      setLoad((prev) =>
        prev.kind === "ok"
          ? { ...prev, facets: found.facets, facetsApproximate: found.approximate }
          : prev,
      );
    });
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
      // The counts come with the first page only: keep them.
      setLoad((prev) =>
        prev.kind === "ok"
          ? {
              ...appendFeedPage(prev, next),
              facets: prev.facets,
              facetsApproximate: prev.facetsApproximate,
            }
          : next,
      );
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
        <FilterBar
          controls={controls}
          level={lastLevel}
          queryError={load.field === "q" ? load.message : null}
          onChange={navigate}
        />
        {load.field === "q" ? null : alert}
      </div>
    );
  }

  const {
    state,
    threshold,
    hiddenBelow,
    hiddenCount,
    hiddenCapped,
    items,
    next,
    level,
    facets,
    facetsApproximate,
    newSince,
  } = load;
  const newCount = facets?.new ?? 0;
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
        onShowBelow={(on) => navigate((current) => ({ ...current, showBelow: on }))}
      />
      <FilterBar
        controls={controls}
        level={level}
        facets={facets}
        approximate={facetsApproximate}
        queryError={failed?.field === "q" ? failed.message : null}
        onChange={navigate}
      />
      {newCount > 0 || controls.newOnly ? (
        <div
          className="flex flex-wrap items-center gap-2 text-sm"
          role="status"
          data-testid="feed-new-since"
        >
          <Sparkles className="size-4 text-primary" aria-hidden="true" />
          <span className="font-medium">{newSinceMessage(newCount)}</span>
          <Button
            type="button"
            size="sm"
            variant={controls.newOnly ? "secondary" : "outline"}
            aria-pressed={controls.newOnly}
            className="h-7 rounded-full"
            onClick={() => navigate((current) => ({ ...current, newOnly: !current.newOnly }))}
            data-testid="feed-new-only-banner"
          >
            {controls.newOnly ? "Show all" : NEW_ONLY_LABEL}
          </Button>
        </div>
      ) : null}
      {failed && failed.field !== "q" ? (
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
                onClick={() => navigate((current) => ({ ...current, showBelow: true }))}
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
                      onClick={() => navigate(showAllLevels)}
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
                      onClick={() => navigate((current) => ({ ...current, showBelow: true }))}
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
                      onClick={() => navigate(clearFilters)}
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
                  now={now}
                  newSince={newSince}
                  actions={
                    <NotInterestedButton
                      listingId={item.id}
                      onHidden={() => hideCard(item.id)}
                      onRestored={() => void fetchFirst(latestSearch.current)}
                    />
                  }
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
