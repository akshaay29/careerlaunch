// Counts on the feed's filter controls, and the controls that can match nothing (spec-feed-ux).
// The API's `facets` give, per control value, what that control would give with every other
// filter unchanged. Job type and Source chips are multi-select: an off chip counts the current
// selection plus that value (what clicking it gives), an on chip its own cards. In the desktop
// bar, a control whose count is 0 and that is not on is disabled with a reason; an active control
// is never disabled, so it can always be turned off. The phone sheet stages several changes
// before Apply, so there (and while the counts are approximate, in the provisional state) the
// counts are hints only and nothing is disabled.
// Relative imports: node --test erases type-only imports and cannot resolve the "@/" alias.
import type { FeedFacets, FeedLevelFilter } from "../api/types.gen.ts";
import type { FeedControls, FeedJobType, FeedSourceGroup } from "./feed.ts";
import { barLevel } from "./feed.ts";
import type { ExperienceChoice } from "./levels.ts";

type Facets = FeedFacets | null | undefined;

export function sourceGroupCount(facets: Facets, group: FeedSourceGroup): number | null {
  if (!facets) return null;
  const kinds = facets.source_kinds;
  if (group === "careers") return kinds.ats;
  if (group === "boards") return kinds.aggregator;
  return kinds.linkedin;
}

export function jobTypeCount(facets: Facets, type: FeedJobType): number | null {
  return facets ? facets.job_types[type] : null;
}

export function experienceCount(facets: Facets, choice: ExperienceChoice): number | null {
  if (!facets) return null;
  const counts = facets.experience;
  switch (choice) {
    case "any":
      return counts.any;
    case "0":
      return counts.fresher;
    case "1":
      return counts.up_to_1;
    case "2":
      return counts.up_to_2;
    default:
      return counts.up_to_3;
  }
}

/** "Internship (12)", "Internship (~12)" for an approximate count, or the label alone without
 * a count. */
export function withCount(
  label: string,
  count: number | null | undefined,
  approximate = false,
): string {
  if (count === null || count === undefined) return label;
  return `${label} (${approximate ? "~" : ""}${count})`;
}

/** Disabled: nothing would match, and the control is not on (an active one can be turned off). */
export function isDead(count: number | null | undefined, on: boolean): boolean {
  return count === 0 && !on;
}

const SOURCE_REASONS: Record<FeedSourceGroup, string> = {
  careers: "No jobs from company sites in your feed yet",
  boards: "No jobs from remote job boards in your feed yet",
  linkedin: "No LinkedIn jobs in your feed yet",
};

export function sourceReason(group: FeedSourceGroup): string {
  return SOURCE_REASONS[group];
}

export function jobTypeReason(type: FeedJobType): string {
  return type === "internship"
    ? "No internships match your other filters"
    : "No full-time jobs match your other filters";
}

export const REMOTE_REASON = "No remote jobs match your other filters";
export const STATED_REASON = "No job here states the experience it needs";
export const BATCH_REASON = "No job in your feed names a graduation batch yet";
export const NEW_REASON = "Nothing new since your last visit";
export const NEW_ONLY_LABEL = "New only";

/** The batch toggle can act only on jobs that name a batch. */
export function batchDead(facets: Facets, on: boolean): boolean {
  return !on && facets !== null && facets !== undefined && facets.batch_named === 0;
}

/** How many filters are on, for "Filters (N)" on a phone: each job type and Source chip,
 * Remote, an experience bucket other than Any, hide unstated, only my batch and New only. The
 * location (in the compact bar) and the sort are not counted. */
export function activeFilterCount(
  controls: FeedControls,
  level: FeedLevelFilter | null | undefined,
): number {
  const shown = barLevel(controls, level);
  return (
    controls.types.length +
    controls.sources.length +
    (controls.remote ? 1 : 0) +
    (shown.experience !== "any" ? 1 : 0) +
    (shown.hideUnstated ? 1 : 0) +
    (shown.batch && shown.batchYear !== null ? 1 : 0) +
    (controls.newOnly ? 1 : 0)
  );
}

/** "Filters" or "Filters (3)". */
export function filtersButtonLabel(count: number): string {
  return count > 0 ? `Filters (${count})` : "Filters";
}
