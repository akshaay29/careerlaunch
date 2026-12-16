// Experience and graduation-batch display rules (spec-experience-and-batch-filter; pure, so
// they can be unit tested with node --test). Relative imports: node --test erases type-only
// imports and cannot resolve the "@/" alias.
import type { FeedLevelFilter, ListingOut, ScoreAdjustment } from "../api/types.gen.ts";
import { relativeDays } from "./listing-age.ts";

/** The feed's experience bucket: `any` (no filter) or the most years a Listing may ask for. */
export type ExperienceChoice = "any" | "0" | "1" | "2" | "3";

export const EXPERIENCE_CHOICES: ReadonlyArray<{ value: ExperienceChoice; label: string }> = [
  { value: "any", label: "Any" },
  { value: "0", label: "Fresher" },
  { value: "1", label: "Up to 1 yr" },
  { value: "2", label: "Up to 2 yrs" },
  { value: "3", label: "Up to 3 yrs" },
];

export const EXPERIENCE_LABEL = "Experience";
export const EXPERIENCE_NOT_STATED = "Experience not stated";
export const HIDE_UNSTATED_LABEL = "Hide jobs that don't state experience";
export const GRADUATION_YEAR_LABEL = "Graduation year";
export const BATCH_FILTER_LABEL = "Only show jobs open to my batch";

const CHOICE_VALUES: readonly string[] = EXPERIENCE_CHOICES.map((c) => c.value);

/** Whether a string is a valid experience choice (e.g. a URL parameter). */
export function isExperienceChoice(value: unknown): value is ExperienceChoice {
  return typeof value === "string" && CHOICE_VALUES.includes(value);
}

/** The choice for a Preferences bucket (null or out of range: `any`). */
export function experienceChoice(maxYears: number | null | undefined): ExperienceChoice {
  const value = String(maxYears);
  return maxYears !== null && maxYears !== undefined && isExperienceChoice(value) && value !== "any"
    ? value
    : "any";
}

/** The Preferences bucket of a choice (`any`: null). */
export function experienceYears(choice: ExperienceChoice): number | null {
  return choice === "any" ? null : Number(choice);
}

/** The label of a bucket: "Fresher", "Up to 2 yrs", "Any". */
export function experienceChoiceLabel(maxYears: number | null | undefined): string {
  const choice = experienceChoice(maxYears);
  return EXPERIENCE_CHOICES.find((c) => c.value === choice)?.label ?? "Any";
}

function years(n: number): string {
  return n === 1 ? "1 yr" : `${n} yrs`;
}

/**
 * The experience badge of a Listing: "Freshers welcome" (asks for 0 years, no maximum),
 * "0–2 yrs", "1–3 yrs", "2+ yrs", "1 yr"; null when it states nothing.
 */
export function experienceBadge(
  min: number | null | undefined,
  max: number | null | undefined,
): string | null {
  if (min === null || min === undefined) return null;
  const top = max ?? null;
  if (min === 0 && (top === null || top === 0)) return "Freshers welcome";
  if (top === null) return `${min}+ yrs`;
  if (top === min) return years(min);
  return `${min}–${top} yrs`;
}

/**
 * The batch badge: "2025 batch", "2025–26 batch" (consecutive years), "2024, 2026 batch";
 * null without batches.
 */
export function batchBadge(batches: readonly number[] | null | undefined): string | null {
  const sorted = [...new Set(batches ?? [])].sort((a, b) => a - b);
  if (sorted.length === 0) return null;
  const consecutive = sorted.every((year, i) => i === 0 || year === sorted[i - 1] + 1);
  if (sorted.length === 1) return `${sorted[0]} batch`;
  if (consecutive) {
    const last = sorted[sorted.length - 1];
    const sameCentury = Math.floor(sorted[0] / 100) === Math.floor(last / 100);
    return `${sorted[0]}–${sameCentury ? String(last % 100).padStart(2, "0") : last} batch`;
  }
  return `${sorted.join(", ")} batch`;
}

export type LevelTags = {
  /** The experience badge, or null when not stated. */
  experience: string | null;
  /** The muted "Experience not stated" tag is shown. */
  unstated: boolean;
  /** The batch badge, or null. */
  batch: string | null;
};

/** The level tags of a Listing card, detail page or top-match card. */
export function levelTags(
  listing: Pick<ListingOut, "experience_min_years" | "experience_max_years" | "eligible_batches">,
): LevelTags {
  const experience = experienceBadge(listing.experience_min_years, listing.experience_max_years);
  return {
    experience,
    unstated: experience === null,
    batch: batchBadge(listing.eligible_batches),
  };
}

/** The feed's effective level filters before a response says otherwise. */
export const NO_LEVEL_FILTER: FeedLevelFilter = {
  experience_max_years: null,
  hide_unstated_experience: false,
  batch_filter: false,
  batch_year: null,
};

/** Whether the level filters narrow the feed (an empty feed then says filters match nothing). */
export function levelFilterActive(level: FeedLevelFilter | null | undefined): boolean {
  if (!level) return false;
  return (
    level.experience_max_years !== null ||
    level.hide_unstated_experience ||
    (level.batch_filter && level.batch_year !== null)
  );
}

/** "Only my batch (2026)", or null without a graduation year (the toggle is not shown). */
export function batchToggleLabel(batchYear: number | null | undefined): string | null {
  return batchYear === null || batchYear === undefined ? null : `Only my batch (${batchYear})`;
}

/** One "Why this score" line for a Match Score adjustment. */
export function adjustmentLine(adjustment: ScoreAdjustment): string {
  const points = `${adjustment.points} points`;
  if (adjustment.name === "level_fit") {
    const bonus = `+${adjustment.points} points`;
    const you = adjustment.inferred
      ? "you're a fresher (from your graduation year)"
      : `you chose ${experienceChoiceLabel(adjustment.student_max_years).toLowerCase()}`;
    const asks = experienceBadge(adjustment.listing_min_years, null);
    if (asks === null) return `An internship fits your level; ${you}: ${bonus}`;
    return `${asks === "Freshers welcome" ? asks : `Asks for ${asks}`}; ${you}: ${bonus}`;
  }
  // spec-fresher-polish (algo 4).
  if (adjustment.name === "seniority") {
    const marker = adjustment.title_marker ? `“${adjustment.title_marker}” in the title` : "The title";
    const level = experienceChoiceLabel(adjustment.student_max_years).toLowerCase();
    return `${marker} marks a senior role; your level is ${level}: ${points}`;
  }
  if (adjustment.name === "unstated_experience") {
    const chose = experienceChoiceLabel(adjustment.student_max_years).toLowerCase();
    return `The job doesn't say how much experience it wants; you chose ${chose}: ${points}`;
  }
  if (adjustment.name === "old_posting") {
    const age = adjustment.age_days != null ? relativeDays(adjustment.age_days) : "long ago";
    return `Posted ${age}, it may be closed: ${points}`;
  }
  if (adjustment.name === "experience") {
    const asks = experienceBadge(adjustment.listing_min_years, null) ?? "more experience";
    const chose = experienceChoiceLabel(adjustment.student_max_years).toLowerCase();
    return `Asks for ${asks}; you chose ${chose}: ${points}`;
  }
  const open = batchBadge(adjustment.eligible_batches) ?? "other batches";
  const year = adjustment.batch_year ?? "another year";
  if (adjustment.info) {
    // The batch filter is off: a hint, not a penalty.
    return `Open to the ${open} only; you graduate in ${year} (no points taken: your batch filter is off)`;
  }
  return `Open to the ${open} only; you graduate in ${year}: ${points}`;
}
