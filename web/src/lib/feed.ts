// Display rules for the ranked feed (Story 3.3; pure, so they can be unit tested with node --test).
// Relative imports: node --test erases type-only imports and cannot resolve the "@/" alias.
import type { Feed, FeedItem, FeedLevelFilter, GetFeedData } from "../api/types.gen.ts";
import { FEED_PATH } from "./auth-paths.ts";
import {
  EXPERIENCE_CHOICES,
  type ExperienceChoice,
  HIDE_UNSTATED_LABEL,
  NO_LEVEL_FILTER,
  batchToggleLabel,
  experienceChoice,
  isExperienceChoice,
  levelFilterActive,
} from "./levels.ts";
import { AGGREGATOR_SOURCES, ATS_SOURCES } from "./listings.ts";

export { FEED_PATH };

export const FEED_PAGE_SIZE = 20;

/** The URL parameter of the "Show below my threshold" toggle: `below=1`. */
export const BELOW_PARAM = "below";
/** The filter bar's URL parameters: `type` (repeatable), `remote=1`, `loc`, `src`
 * (repeatable) and `sort`. */
export const TYPE_PARAM = "type";
export const SOURCE_PARAM = "src";
export const REMOTE_PARAM = "remote";
export const LOCATION_PARAM = "loc";
export const SORT_PARAM = "sort";
/** Per-session overrides of the Preferences' level filters (spec-experience-and-batch-filter):
 * `exp=any|0|1|2|3`, `unstated=hide|show`, `batch=on|off`. Absent: the Preferences apply. */
export const EXPERIENCE_PARAM = "exp";
export const UNSTATED_PARAM = "unstated";
export const BATCH_PARAM = "batch";
/** spec-feed-ux: "New only" (`new=1`). */
export const NEW_PARAM = "new";
/** spec-fresher-polish: the keyword search (`q`), over title, company and skills. */
export const QUERY_PARAM = "q";
/** The API's keyword limits (letters or digits, characters). */
export const QUERY_MIN_CHARS = 2;
export const QUERY_MAX_CHARS = 100;

/** The API's location filter limit, and how long the location input waits before searching. */
export const LOCATION_MAX_CHARS = 100;
export const LOCATION_DEBOUNCE_MS = 400;
/** The feed's threshold slider moves in steps of 5, and saves once it rests this long (each
 * arrow key press commits a value). */
export const THRESHOLD_STEP = 5;
export const THRESHOLD_SAVE_DEBOUNCE_MS = 600;

export type FeedJobType = "internship" | "full_time";
export type FeedSort = "score" | "newest";

export const FEED_JOB_TYPES: ReadonlyArray<{ value: FeedJobType; label: string }> = [
  { value: "internship", label: "Internship" },
  { value: "full_time", label: "Full-time" },
];
/** The feed's Source filter: groups of the API's Source ids. */
export type FeedSourceGroup = "careers" | "boards" | "linkedin";
export const FEED_SOURCE_GROUPS: ReadonlyArray<{
  value: FeedSourceGroup;
  label: string;
  sources: readonly string[];
}> = [
  { value: "careers", label: "Company sites", sources: ATS_SOURCES },
  { value: "boards", label: "Remote job boards", sources: AGGREGATOR_SOURCES },
  { value: "linkedin", label: "LinkedIn", sources: ["linkedin"] },
];

export const FEED_SORTS: ReadonlyArray<{ value: FeedSort; label: string }> = [
  { value: "score", label: "Best match" },
  { value: "newest", label: "Newest" },
];

/** What the feed shows: its filters, sort and the below-threshold toggle (all in the URL). */
export type FeedControls = {
  types: FeedJobType[];
  sources: FeedSourceGroup[];
  remote: boolean;
  location: string;
  sort: FeedSort;
  showBelow: boolean;
  /** Level overrides; null = the Preferences value. */
  experience: ExperienceChoice | null;
  unstated: "hide" | "show" | null;
  batch: "on" | "off" | null;
  /** spec-feed-ux: only Listings new since my last visit (`new=1`). */
  newOnly: boolean;
  /** spec-fresher-polish: keywords (`q`); "" = none. */
  query: string;
};

export const DEFAULT_FEED_CONTROLS: FeedControls = {
  types: [],
  sources: [],
  remote: false,
  location: "",
  sort: "score",
  showBelow: false,
  experience: null,
  unstated: null,
  batch: null,
  newOnly: false,
  query: "",
};

export const SHOW_BELOW_LABEL = "Show below my threshold";
export const BELOW_THRESHOLD_LABEL = "Below your threshold";
export const PROVISIONAL_MESSAGE =
  "Scores are being prepared. These are early matches from the newest Listings.";
export const SETUP_NEEDED_MESSAGE =
  "Add your skills and job preferences to see Listings ranked for you.";
export const BELOW_THRESHOLD_EMPTY_MESSAGE =
  "No Listings meet your threshold yet. You can show the ones below it.";
export const NOTHING_TO_RANK_MESSAGE = "No Listings match your Preferences yet.";
export const FILTERED_EMPTY_MESSAGE = "No Listings match these filters.";

/** Whether the toggle is on: only `below=1` (the first value when repeated). */
export function belowFromParam(value: string | string[] | null | undefined): boolean {
  const first = Array.isArray(value) ? value[0] : value;
  return first === "1";
}

type ParamValue = string | string[] | null | undefined;

function first(value: ParamValue): string | undefined {
  return (Array.isArray(value) ? value[0] : value) ?? undefined;
}

function all(value: ParamValue): string[] {
  if (value === null || value === undefined) return [];
  return Array.isArray(value) ? value : [value];
}

// Control characters the API rejects in a location (Cc and the bidi controls, as in
// Preferences text). Whitespace controls (tab, newline) become a space; the rest are dropped.
const WHITESPACE_CONTROLS = /[\t\n\v\f\r]/g;
const OTHER_CONTROLS = /[\p{Cc}‪-‮⁦-⁩]/gu;

/** A location as the API takes it: control characters removed, trimmed, at most 100
 * characters (code points). */
export function cleanLocation(value: string): string {
  const plain = value.replace(WHITESPACE_CONTROLS, " ").replace(OTHER_CONTROLS, "");
  return [...plain.trim()].slice(0, LOCATION_MAX_CHARS).join("").trim();
}

/** Keywords as the feed sends them: cleaned like a location, at most 100 characters, and ""
 * unless they hold at least 2 letters or digits (the API's minimum). */
export function cleanQuery(value: string): string {
  const plain = value.replace(WHITESPACE_CONTROLS, " ").replace(OTHER_CONTROLS, "");
  const text = [...plain.trim()].slice(0, QUERY_MAX_CHARS).join("").trim();
  const letters = text.match(/[\p{L}\p{N}]/gu)?.length ?? 0;
  return letters >= QUERY_MIN_CHARS ? text : "";
}

/** Shown beside the Keywords box when the API refuses them without saying why. */
export const QUERY_INVALID_FALLBACK = "These keywords cannot be searched. Try other words.";

/** The API's message for the keywords (`q`) in a 422 problem (`errors: [{loc, msg}]`), or
 * null when the problem is not about them. */
export function queryProblem(problem: unknown): string | null {
  const errors =
    problem && typeof problem === "object" && "errors" in problem
      ? (problem as { errors: unknown }).errors
      : undefined;
  if (!Array.isArray(errors)) return null;
  for (const err of errors) {
    if (!err || typeof err !== "object") continue;
    const { loc, msg } = err as { loc?: unknown; msg?: unknown };
    if (Array.isArray(loc) && loc.map(String).includes(QUERY_PARAM)) {
      return typeof msg === "string" && msg.trim() ? msg.trim() : QUERY_INVALID_FALLBACK;
    }
  }
  return null;
}

/**
 * The controls in `/feed` search params. Unknown values are ignored: `type` keeps only
 * `internship`/`full_time` (deduped, in a fixed order), `remote` and `below` are on only for
 * `1`, `sort` is `newest` or else `score`; `exp`, `unstated` and `batch` are kept only when
 * valid (else the Preferences apply).
 */
export function controlsFromParams(params: Record<string, ParamValue>): FeedControls {
  const types = all(params[TYPE_PARAM]);
  const sources = all(params[SOURCE_PARAM]);
  const experience = first(params[EXPERIENCE_PARAM]);
  const unstated = first(params[UNSTATED_PARAM]);
  const batch = first(params[BATCH_PARAM]);
  return {
    types: FEED_JOB_TYPES.map((t) => t.value).filter((t) => types.includes(t)),
    sources: FEED_SOURCE_GROUPS.map((g) => g.value).filter((g) => sources.includes(g)),
    remote: first(params[REMOTE_PARAM]) === "1",
    location: cleanLocation(first(params[LOCATION_PARAM]) ?? ""),
    sort: first(params[SORT_PARAM]) === "newest" ? "newest" : "score",
    showBelow: belowFromParam(params[BELOW_PARAM]),
    experience: isExperienceChoice(experience) ? experience : null,
    unstated: unstated === "hide" || unstated === "show" ? unstated : null,
    batch: batch === "on" || batch === "off" ? batch : null,
    newOnly: first(params[NEW_PARAM]) === "1",
    query: cleanQuery(first(params[QUERY_PARAM]) ?? ""),
  };
}

/** The controls of a search string made by {@link feedSearch} (or any `/feed` query). */
export function controlsFromSearch(search: string): FeedControls {
  const params = new URLSearchParams(search);
  const record: Record<string, string[]> = {};
  for (const [name, value] of params) (record[name] ??= []).push(value);
  return controlsFromParams(record);
}

/** The search string for the controls (defaults left out), e.g. `type=internship&remote=1`. */
export function feedSearch(controls: FeedControls): string {
  const params = new URLSearchParams();
  for (const type of controls.types) params.append(TYPE_PARAM, type);
  for (const group of controls.sources) params.append(SOURCE_PARAM, group);
  if (controls.remote) params.set(REMOTE_PARAM, "1");
  const location = cleanLocation(controls.location);
  if (location) params.set(LOCATION_PARAM, location);
  if (controls.sort !== "score") params.set(SORT_PARAM, controls.sort);
  if (controls.showBelow) params.set(BELOW_PARAM, "1");
  if (controls.experience !== null) params.set(EXPERIENCE_PARAM, controls.experience);
  if (controls.unstated !== null) params.set(UNSTATED_PARAM, controls.unstated);
  if (controls.batch !== null) params.set(BATCH_PARAM, controls.batch);
  if (controls.newOnly) params.set(NEW_PARAM, "1");
  const query = cleanQuery(controls.query);
  if (query) params.set(QUERY_PARAM, query);
  return params.toString();
}

/** The feed page for the controls (or just the toggle: `/feed?below=1` or `/feed`). */
export function feedHref(controls: boolean | FeedControls): string {
  const full =
    typeof controls === "boolean" ? { ...DEFAULT_FEED_CONTROLS, showBelow: controls } : controls;
  const search = feedSearch(full);
  return search ? `${FEED_PATH}?${search}` : FEED_PATH;
}

/** Whether a level override is set (the feed differs from the Preferences' defaults). */
export function hasLevelOverrides(controls: FeedControls): boolean {
  return controls.experience !== null || controls.unstated !== null || controls.batch !== null;
}

/** Whether a filter, a level override or a non-default sort is set ("Clear filters" is
 * offered). */
export function hasActiveFilters(controls: FeedControls): boolean {
  return (
    controls.types.length > 0 ||
    controls.sources.length > 0 ||
    controls.remote ||
    cleanLocation(controls.location) !== "" ||
    controls.sort !== "score" ||
    controls.newOnly ||
    cleanQuery(controls.query) !== "" ||
    hasLevelOverrides(controls)
  );
}

/** Whether a filter narrows the feed (job type, Source, remote, location, or the level
 * filters the API applied, `level`; the sort is no filter): an empty feed then says the
 * filters match nothing. */
export function isFiltered(controls: FeedControls, level?: FeedLevelFilter | null): boolean {
  return (
    controls.types.length > 0 ||
    controls.sources.length > 0 ||
    controls.remote ||
    cleanLocation(controls.location) !== "" ||
    controls.newOnly ||
    cleanQuery(controls.query) !== "" ||
    levelFilterActive(level)
  );
}

/** What the filter bar shows for the level filters: the URL's overrides, else what the API
 * applied (`level`, from the Preferences). */
export function barLevel(
  controls: FeedControls,
  level: FeedLevelFilter | null | undefined,
): { experience: ExperienceChoice; hideUnstated: boolean; batch: boolean; batchYear: number | null } {
  const applied = level ?? NO_LEVEL_FILTER;
  return {
    experience: controls.experience ?? experienceChoice(applied.experience_max_years),
    hideUnstated:
      controls.unstated !== null ? controls.unstated === "hide" : applied.hide_unstated_experience,
    batch: controls.batch !== null ? controls.batch === "on" : applied.batch_filter,
    batchYear: applied.batch_year,
  };
}

/** "Clear filters": the default filters and sort, and the Preferences' level filters again;
 * the below-threshold toggle stays. */
export const SHOW_ALL_LEVELS_LABEL = "Show all levels";

/**
 * "Show all levels": every level filter off for this session (`exp=any&unstated=show&batch=off`),
 * whatever the Preferences say.
 */
export function showAllLevels(controls: FeedControls): FeedControls {
  return { ...controls, experience: "any", unstated: "show", batch: "off" };
}

/** Whether the level filters the bar shows narrow the feed (so "Show all levels" is offered). */
export function levelsNarrow(
  controls: FeedControls,
  level: FeedLevelFilter | null | undefined,
): boolean {
  const shown = barLevel(controls, level);
  return (
    shown.experience !== "any" || shown.hideUnstated || (shown.batch && shown.batchYear !== null)
  );
}

export function clearFilters(controls: FeedControls): FeedControls {
  return { ...DEFAULT_FEED_CONTROLS, showBelow: controls.showBelow };
}

/** A job type chip turned on or off. */
export function toggleType(controls: FeedControls, type: FeedJobType): FeedControls {
  const on = controls.types.includes(type);
  const types = on
    ? controls.types.filter((t) => t !== type)
    : FEED_JOB_TYPES.map((t) => t.value).filter((t) => t === type || controls.types.includes(t));
  return { ...controls, types };
}

/** A Source chip turned on or off (kept in the fixed chip order). */
export function toggleSource(controls: FeedControls, group: FeedSourceGroup): FeedControls {
  const current = controls.sources;
  const on = current.includes(group);
  const sources = on
    ? current.filter((g) => g !== group)
    : FEED_SOURCE_GROUPS.map((g) => g.value).filter((g) => g === group || current.includes(g));
  return { ...controls, sources };
}

/** The API Source ids of the chosen groups (the feed's repeatable `source` filter). */
export function sourceIds(groups: readonly FeedSourceGroup[]): string[] {
  return FEED_SOURCE_GROUPS.filter((g) => groups.includes(g.value)).flatMap((g) => [
    ...g.sources,
  ]);
}

type FeedApiQuery = NonNullable<GetFeedData["query"]>;

/** The `getFeed` query for one page (only non-default filters are sent). */
export function feedQuery(controls: boolean | FeedControls, cursor?: string | null): FeedApiQuery {
  const full =
    typeof controls === "boolean" ? { ...DEFAULT_FEED_CONTROLS, showBelow: controls } : controls;
  const query: FeedApiQuery = { limit: FEED_PAGE_SIZE, show_below_threshold: full.showBelow };
  if (full.types.length > 0) query.job_type = [...full.types];
  // Every group chosen is the same as none: send no filter (it would only drop Sources no
  // group names, like the Student's own added jobs).
  if (full.sources.length > 0 && full.sources.length < FEED_SOURCE_GROUPS.length) {
    query.source = sourceIds(full.sources);
  }
  const location = cleanLocation(full.location);
  if (location) query.location = location;
  if (full.remote) query.remote = true;
  if (full.sort !== "score") query.sort = full.sort;
  // Level overrides only: left out, the API applies the Student's Preferences.
  if (full.experience !== null) query.experience = full.experience;
  if (full.unstated !== null) query.hide_unstated_experience = full.unstated === "hide";
  if (full.batch !== null) query.batch_filter = full.batch === "on";
  if (full.newOnly) query.new_only = true;
  const keywords = cleanQuery(full.query);
  if (keywords) query.q = keywords;
  if (cursor) query.cursor = cursor;
  return query;
}

/** The feed page's own first-page query: asks for the filter counts (unless `facets` is
 * false: the page already has them) and, with `recordVisit` (the first fetch of a page load),
 * records the visit ("new since your last visit"). Pages after the first are plain
 * `feedQuery`. */
export function feedPageQuery(
  controls: FeedControls,
  cursor?: string | null,
  { recordVisit = false, facets = true }: { recordVisit?: boolean; facets?: boolean } = {},
): FeedApiQuery {
  const query = feedQuery(controls, cursor);
  if (!cursor) {
    if (facets) query.include_facets = true;
    // Once per page load only (the caller decides), never on a refetch.
    if (recordVisit) query.record_visit = true;
  }
  return query;
}

/** spec-fresher-polish: the counts come in a second request after the cards are shown (so
 * they never delay them): the first-page query with `include_facets` and one card only. */
export function facetsQuery(controls: FeedControls): FeedApiQuery {
  return { ...feedPageQuery(controls, null, { facets: true }), limit: 1 };
}

/**
 * "N Listings are" / "1 Listing is", or "N+ Listings are" when the API's count is only a lower
 * bound (`hidden_below_threshold_capped`: a provisional feed scored a capped candidate set).
 * The feed notice and the dashboard's Top matches card both use it, so they read the same.
 */
export function belowThresholdCount(count: number, capped = false): string {
  if (capped) return `${count}+ Listings are`;
  return count === 1 ? "1 Listing is" : `${count} Listings are`;
}

/** The notice above a feed that hides Listings below the threshold. With filters set, the
 * count is for the filters (so a smaller number than the dashboard's is not a mismatch). */
export function hiddenNotice(
  count: number,
  threshold: number,
  { capped = false, filtered = false }: { capped?: boolean; filtered?: boolean } = {},
): string {
  const scope = filtered ? " matching your filters" : "";
  const [subject, verb] = splitVerb(belowThresholdCount(count, capped));
  return `${subject}${scope} ${verb} below your threshold of ${threshold}.`;
}

function splitVerb(phrase: string): [string, string] {
  const at = phrase.lastIndexOf(" ");
  return [phrase.slice(0, at), phrase.slice(at + 1)];
}

/** A slider value: a whole number from 0 to 100. */
export function clampThreshold(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(100, Math.max(0, Math.round(value)));
}

/** The score badge: "72 / 100". */
export function scoreBadge(score: number): string {
  return `${score} / 100`;
}

/** Appends a page, dropping Listings already shown. */
export function mergeFeedPages(current: FeedItem[], next: FeedItem[]): FeedItem[] {
  const seen = new Set(current.map((item) => item.id));
  return [...current, ...next.filter((item) => !seen.has(item.id))];
}

type LoadedPage = {
  items: FeedItem[];
  hiddenBelow: boolean;
  hiddenCount: number;
  hiddenCapped: boolean;
};

/**
 * The feed after Load more: the next page's items appended. The below-threshold count is
 * kept from the first page (the API counts it there only; a cursor page returns 0).
 */
export function appendFeedPage<T extends LoadedPage>(current: T, next: T): T {
  return {
    ...next,
    hiddenBelow: current.hiddenBelow,
    hiddenCount: current.hiddenCount,
    hiddenCapped: current.hiddenCapped,
    items: mergeFeedPages(current.items, next.items),
  };
}

/** The neutral status line above the list (provisional only), or null. */
export function feedNotice(state: Feed["state"]): string | null {
  return state === "provisional" ? PROVISIONAL_MESSAGE : null;
}

/**
 * What an empty feed says. `setup_needed` gets the finish-setup prompt. The toggle is offered
 * only when the API says Listings are hidden below the threshold (`hidden_below_threshold`).
 * With filters set (`filtered`), an otherwise empty feed says the filters match nothing.
 */
export function feedEmptyMessage(
  state: Feed["state"],
  hiddenBelowThreshold: boolean,
  filtered = false,
): string {
  if (state === "setup_needed") return SETUP_NEEDED_MESSAGE;
  if (hiddenBelowThreshold) return BELOW_THRESHOLD_EMPTY_MESSAGE;
  return filtered ? FILTERED_EMPTY_MESSAGE : NOTHING_TO_RANK_MESSAGE;
}

/**
 * The bar's labels of the filters that narrow the feed, in bar order: job types, Sources,
 * "Remote", the location in quotes, then the level filters shown ("Fresher", "Hide jobs that
 * don't state experience", "Only my batch (2027)"). The sort is no filter.
 */
export function activeFilterNames(
  controls: FeedControls,
  level: FeedLevelFilter | null | undefined,
): string[] {
  const names: string[] = [];
  for (const type of FEED_JOB_TYPES) if (controls.types.includes(type.value)) names.push(type.label);
  for (const group of FEED_SOURCE_GROUPS) {
    if (controls.sources.includes(group.value)) names.push(group.label);
  }
  if (controls.remote) names.push("Remote");
  const location = cleanLocation(controls.location);
  if (location !== "") names.push(`“${location}”`);
  const keywords = cleanQuery(controls.query);
  if (keywords !== "") names.push(`“${keywords}”`);
  const shown = barLevel(controls, level);
  if (shown.experience !== "any") {
    names.push(EXPERIENCE_CHOICES.find((c) => c.value === shown.experience)?.label ?? "");
  }
  if (shown.hideUnstated) names.push(HIDE_UNSTATED_LABEL);
  const batch = shown.batch ? batchToggleLabel(shown.batchYear) : null;
  if (batch) names.push(batch);
  return names.filter((name) => name !== "");
}

export const LOWER_THRESHOLD_LABEL = "Lower your threshold";

/** "Lower your threshold (70)": the button names the current threshold. */
export function lowerThresholdLabel(threshold: number): string {
  return `${LOWER_THRESHOLD_LABEL} (${threshold})`;
}

/** What an empty, ranked feed offers: its message and which way-out buttons apply. */
export type EmptyFeedSummary = {
  message: string;
  showAllLevels: boolean;
  clearFilters: boolean;
  showBelow: boolean;
  lowerThreshold: boolean;
};

/**
 * The empty state of a ranked (ready or provisional) feed. With filters set it names them and
 * the threshold: "No jobs match Fresher + Only my batch (2027) at your threshold of 70."
 * (with the below-threshold toggle on, the threshold is left out: it hides nothing). Buttons
 * are offered only when they would change something: "Show all levels" when a level filter
 * narrows, "Clear filters" when this page set a narrowing filter or level override, and
 * "Show below my threshold" and "Lower your threshold (70)" when Listings are hidden below the
 * threshold (the toggle off, the threshold above 0).
 */
export function emptyFeedSummary(
  controls: FeedControls,
  level: FeedLevelFilter | null | undefined,
  { threshold, hiddenBelow, state }: { threshold: number; hiddenBelow: boolean; state: Feed["state"] },
): EmptyFeedSummary {
  const names = activeFilterNames(controls, level);
  const thresholdApplies = !controls.showBelow && threshold > 0;
  const atThreshold = thresholdApplies ? ` at your threshold of ${threshold}` : "";
  const message =
    names.length > 0
      ? `No jobs match ${names.join(" + ")}${atThreshold}.`
      : feedEmptyMessage(state, hiddenBelow, false);
  return {
    message,
    showAllLevels: levelsNarrow(controls, level),
    // A filter of this page that narrows (isFiltered without the Preferences' levels, which
    // clearing does not remove) or a level override; never for the sort alone.
    clearFilters: isFiltered(controls) || hasLevelOverrides(controls),
    showBelow: thresholdApplies && hiddenBelow,
    lowerThreshold: thresholdApplies && hiddenBelow,
  };
}

/** Whether a further page no longer fits the one shown (its state or threshold changed), so
 * the feed should reload from the first page instead of appending. */
export function feedChanged(
  current: Pick<Feed, "state" | "threshold">,
  next: Pick<Feed, "state" | "threshold">,
): boolean {
  return current.state !== next.state || current.threshold !== next.threshold;
}

// --------------------------------------------------------------------------- spec-fresher-polish

/**
 * A change of the feed's controls: the next controls, or a function of the current ones. A
 * control sends a function (`(c) => toggleType(c, "internship")`) so that a second click
 * before the URL has caught up builds on the first instead of on the stale URL.
 */
export type ControlsUpdate = FeedControls | ((current: FeedControls) => FeedControls);

export function applyControlsUpdate(current: FeedControls, update: ControlsUpdate): FeedControls {
  return typeof update === "function" ? update(current) : update;
}

/** How long a requested URL may lag before the page trusts the URL again (a Back press or
 * another tab's navigation then wins). */
export const PENDING_CONTROLS_MS = 3000;

/** The last controls the page asked the router for (as a {@link feedSearch} string), and when. */
export type PendingControls = { search: string; at: number } | null;

/**
 * The controls a change should build on: the last requested ones while the URL has not caught
 * up with them (and they are younger than {@link PENDING_CONTROLS_MS}), else the URL's.
 */
export function latestControls(
  urlSearch: string,
  pending: PendingControls,
  now: number,
): FeedControls {
  if (pending && pending.search !== urlSearch && now - pending.at < PENDING_CONTROLS_MS) {
    return controlsFromSearch(pending.search);
  }
  return controlsFromSearch(urlSearch);
}

/** The pending request once the URL shows it (or it is too old): cleared. */
export function settlePending(
  urlSearch: string,
  pending: PendingControls,
  now: number,
): PendingControls {
  if (!pending) return null;
  if (pending.search === urlSearch || now - pending.at >= PENDING_CONTROLS_MS) return null;
  return pending;
}
