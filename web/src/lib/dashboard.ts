// The dashboard (Release 3): onboarding check, setup checklist, Tracker summary, deadlines and
// refresh lines. Pure, so they can be unit tested with node --test.
// Relative imports: node --test cannot resolve the "@/" alias.
import type {
  ApplicationSummary,
  ConsentStatus,
  Feed,
  PreferencesOut,
  ProviderKeyMeta,
  RefreshStatus,
  SkillProfileOut,
} from "../api/types.gen.ts";
import { DASHBOARD_PATH, FEED_PATH } from "./auth-paths.ts";
import { boardColumnHref } from "./board.ts";
import { SETTINGS_CONSENT_PATH } from "./consent.ts";
import {
  NOTHING_TO_RANK_MESSAGE,
  SETUP_NEEDED_MESSAGE,
  belowThresholdCount,
  feedHref,
  feedNotice,
} from "./feed.ts";
import { SETTINGS_PREFERENCES_PATH } from "./preferences.ts";
import { PROVIDER_RUNS_PURPOSE, SETTINGS_PROVIDER_KEY_PATH } from "./provider-key.ts";
import { blockInfo, doneMessage, failureMessage, formatCountdown, msUntil, progressLabel } from "./refresh.ts";
import { SETTINGS_SKILLS_PATH } from "./skill-profile.ts";
import { type ApplicationStatus, statusLabel } from "./tracker.ts";

export { DASHBOARD_PATH, FEED_PATH };

/** The toast when onboarding is finished (on the way to the dashboard). */
export const ONBOARDING_DONE_TOAST = "You're set up. Welcome to your dashboard.";

/** Onboarding is finished once Preferences were saved (its last required step). A failed
 * read (null) never sends anyone back to onboarding. */
export function needsOnboarding(preferences: Pick<PreferencesOut, "saved"> | null): boolean {
  return preferences !== null && !preferences.saved;
}

/** "Good morning" (5–11 h), "Good afternoon" (12–16 h), else "Good evening". */
export function greeting(hour: number): string {
  if (hour >= 5 && hour < 12) return "Good morning";
  if (hour >= 12 && hour < 17) return "Good afternoon";
  return "Good evening";
}

// --------------------------------------------------------------------------- setup checklist

export type CheckState = "done" | "todo" | "unknown";
export type ChecklistKey = "skills" | "preferences" | "consent" | "apify";

export type ChecklistItem = {
  key: ChecklistKey;
  label: string;
  description: string;
  href: string;
  optional: boolean;
  state: CheckState;
};

/** What the checklist is computed from; `null` or `undefined` means it could not be read. */
export type ChecklistSources = {
  skillProfile?: Pick<SkillProfileOut, "status" | "skills" | "custom"> | null;
  preferences?: Pick<PreferencesOut, "saved"> | null;
  consents?: readonly Pick<ConsentStatus, "purpose" | "status">[] | null;
  /** `usable` false: keys exist but none can run (all off, invalid or out of credit). */
  providerKey?: (Pick<ProviderKeyMeta, "has_key" | "needs_reentry"> & { usable?: boolean }) | null;
};

export const APIFY_STALLED_DESCRIPTION =
  "All your keys are off or out of credit. Open Apify connection.";

function state<T>(value: T | null | undefined, done: (v: T) => boolean): CheckState {
  if (value === null || value === undefined) return "unknown";
  return done(value) ? "done" : "todo";
}

/**
 * The setup items in order: Skill Profile (at least one skill), Preferences (saved),
 * consent (provider runs granted: what collection needs) and the optional Apify connection (a
 * key stored that does not need re-entry).
 */
export function setupChecklist(sources: ChecklistSources): ChecklistItem[] {
  return [
    {
      key: "skills",
      label: "Skill Profile",
      description: "Upload your Resume and check the skills we read from it.",
      href: SETTINGS_SKILLS_PATH,
      optional: false,
      state: state(
        sources.skillProfile,
        // Any skill counts, whatever the Resume parse said: hand-typed skills leave the status
        // "none" or "unreadable".
        (p) => p.skills.length + p.custom.length > 0,
      ),
    },
    {
      key: "preferences",
      label: "Preferences",
      description: "Role titles, locations and your Match Score threshold.",
      href: SETTINGS_PREFERENCES_PATH,
      optional: false,
      state: state(sources.preferences, (p) => p.saved),
    },
    {
      key: "consent",
      label: "Consent",
      description: "Agree to provider runs so fresh jobs can be collected for you.",
      href: SETTINGS_CONSENT_PATH,
      optional: false,
      state: state(sources.consents, (list) =>
        list.some((c) => c.purpose === PROVIDER_RUNS_PURPOSE && c.status === "granted"),
      ),
    },
    {
      key: "apify",
      label: "Apify connection",
      description:
        sources.providerKey?.has_key && sources.providerKey.usable === false
          ? APIFY_STALLED_DESCRIPTION
          : "Connect your own Apify account to collect LinkedIn jobs on demand.",
      href: SETTINGS_PROVIDER_KEY_PATH,
      optional: true,
      state: state(
        sources.providerKey,
        (k) => k.has_key && !k.needs_reentry && k.usable !== false,
      ),
    },
  ];
}

/** Done / total of the REQUIRED items, and the percentage for the progress bar. */
export function checklistProgress(items: readonly ChecklistItem[]): {
  done: number;
  total: number;
  percent: number;
} {
  const required = items.filter((i) => !i.optional);
  const done = required.filter((i) => i.state === "done").length;
  const total = required.length;
  return { done, total, percent: total === 0 ? 100 : Math.round((done / total) * 100) };
}

/** The checklist shows while any required item is not done (the optional one never keeps it
 * on screen). */
export function showChecklist(items: readonly ChecklistItem[]): boolean {
  return items.some((i) => !i.optional && i.state !== "done");
}

/**
 * How the setup checklist renders: the full card while a required item is known to be to do;
 * only a small "Couldn't check your setup" line with Try again when every required item left
 * is one that could not be checked (a set-up Student is not shown a checklist because a read
 * failed); nothing once every required item is done.
 */
export function checklistDisplay(items: readonly ChecklistItem[]): "card" | "retry" | "hidden" {
  const required = items.filter((i) => !i.optional);
  if (required.some((i) => i.state === "todo")) return "card";
  if (required.some((i) => i.state === "unknown")) return "retry";
  return "hidden";
}

/** Whether any item (optional ones too) could not be checked: the card offers Try again. */
export function hasUnknown(items: readonly ChecklistItem[]): boolean {
  return items.some((i) => i.state === "unknown");
}

// --------------------------------------------------------------------------- top matches

export const TOP_MATCHES_LIMIT = 5;

/** What an empty Top matches card says, by the feed's state. */
export function topMatchesEmptyMessage(
  feed: Pick<
    Feed,
    | "state"
    | "threshold"
    | "hidden_below_threshold"
    | "hidden_below_threshold_count"
    | "hidden_below_threshold_capped"
  >,
): string {
  if (feed.state === "setup_needed") return SETUP_NEEDED_MESSAGE;
  if (feed.hidden_below_threshold) {
    const n = feed.hidden_below_threshold_count;
    const count =
      n > 0 ? ` ${belowThresholdCount(n, feed.hidden_below_threshold_capped)} below it.` : "";
    return (
      `No Listing reaches your Match Score threshold of ${feed.threshold} yet.${count} ` +
      "Open your feed to show them or to lower the threshold."
    );
  }
  return NOTHING_TO_RANK_MESSAGE;
}

/** Where an empty Top matches card's "Open feed" goes: with the below-threshold toggle on
 * when Listings are hidden below the threshold (so they show at once), else the feed. */
export function topMatchesFeedHref(feed: Pick<Feed, "hidden_below_threshold">): string {
  return feed.hidden_below_threshold ? feedHref(true) : FEED_PATH;
}

/** The provisional notice above Top matches (scores still being prepared), or null. */
export function topMatchesNotice(feed: Pick<Feed, "state">): string | null {
  return feedNotice(feed.state);
}

// --------------------------------------------------------------------------- Tracker summary

export type SummaryLink = {
  status: ApplicationStatus;
  label: string;
  count: number;
  href: string;
};

/** One link per Status (lifecycle order, as the API sends them) to its board column. */
export function summaryLinks(summary: Pick<ApplicationSummary, "counts">): SummaryLink[] {
  return summary.counts.map(({ status, count }) => ({
    status,
    label: statusLabel(status),
    count,
    href: boardColumnHref(status),
  }));
}

/** "No applications this week", "1 application this week", "3 applications this week". */
export function appliedThisWeekText(n: number): string {
  if (n === 0) return "No applications this week";
  return n === 1 ? "1 application this week" : `${n} applications this week`;
}

// --------------------------------------------------------------------------- deadlines

export const DASHBOARD_DEADLINES = 5;

/** "overdue", "today", "tomorrow", "in 4 days". */
export function relativeDue(daysLeft: number): string {
  if (daysLeft < 0) return "overdue";
  if (daysLeft === 0) return "today";
  if (daysLeft === 1) return "tomorrow";
  return `in ${daysLeft} days`;
}

// --------------------------------------------------------------------------- refresh card

/** "just now", "12 min ago", "3 h ago", "2 days ago" (null for a missing or bad time). */
export function timeAgo(iso: string | null | undefined, now: number): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return null;
  const minutes = Math.floor(Math.max(0, now - at) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

export type RefreshLines = { lastRun: string; result: string | null; next: string };

/** The refresh card's three lines: when the last run started and how ("2 h ago (scheduled)",
 * "Never"), how it ended, and when the next one may start. */
export function refreshLines(
  status: Pick<
    RefreshStatus,
    | "state"
    | "trigger"
    | "started_at"
    | "added"
    | "reason"
    | "can_refresh"
    | "blocking_reason"
    | "next_allowed_at"
  >,
  now: number,
): RefreshLines {
  const ago = timeAgo(status.started_at, now);
  const how = status.trigger === "manual" ? "you started it" : "scheduled";
  const lastRun = status.state === "none" || ago === null ? "Never" : `${ago} (${how})`;

  let result: string | null;
  if (status.state === "succeeded") result = doneMessage(status.added);
  else if (status.state === "failed") result = failureMessage(status.reason);
  else if (status.state === "refused") {
    result = `Not run: ${blockInfo(status.reason ?? "refused", null, now)?.message ?? "refused."}`;
  } else result = progressLabel(status);

  let next: string;
  if (status.can_refresh) next = "You can refresh now.";
  else if (status.blocking_reason === "in_progress") next = "A collection is running.";
  else if (status.blocking_reason === "cooldown") {
    const ms = msUntil(status.next_allowed_at, now);
    next = ms > 0 ? `Next refresh in ${formatCountdown(ms)}.` : "You can refresh shortly.";
  } else next = blockInfo(status.blocking_reason, null, now)?.message ?? "A refresh can't start right now.";
  return { lastRun, result, next };
}

// --------------------------------------------------------------------------- new jobs (fresher polish)

/** Where "N new jobs since your last visit" goes: the feed's "New only" (`/feed?new=1`). */
export const NEW_JOBS_HREF = `${FEED_PATH}?new=1`;
/** While scores are being recomputed after a refresh, the count is read again this often, at
 * most this many times (about a minute). */
export const NEW_COUNT_POLL_MS = 5000;
export const NEW_COUNT_MAX_POLLS = 12;

/** "1 new job since your last visit" / "5 new jobs from this refresh". */
export function newJobsText(count: number, since: "visit" | "refresh"): string {
  const jobs = count === 1 ? "1 new job" : `${count} new jobs`;
  return since === "visit" ? `${jobs} since your last visit` : `${jobs} from this refresh`;
}

/** Whether to read the refresh's count again: its scores are still being computed and the
 * polls are not used up. */
export function shouldPollNewCount(scoring: boolean, polls: number): boolean {
  return scoring && polls < NEW_COUNT_MAX_POLLS;
}
