// Settings → Job sources (spec-personal-sources): Naukri, Wellfound, Indeed and Unstop, each off until
// the Student turns it on, its jobs private to them. Pure, so it can be unit tested with
// node --test.

export const SETTINGS_JOB_SOURCES_PATH = "/settings/job-sources";

export const PERSONAL_SOURCE_IDS = ["naukri", "wellfound", "indeed", "unstop"] as const;
export type PersonalSourceId = (typeof PERSONAL_SOURCE_IDS)[number];

export const PRIVATE_NOTE =
  "For your own job search: jobs from these sources are shown only to you, never shared with other students.";

type SourceCost = {
  paid: boolean;
  estimated_run_usd: number;
  estimated_monthly_usd: number;
  cadence_hours: number;
};

/** "$0.02" (cents shown; under a cent shows "under $0.01"). */
export function usd(value: number): string {
  if (value > 0 && value < 0.01) return "under $0.01";
  return `$${value.toFixed(2)}`;
}

/** "every 12 hours" / "once a day". */
export function cadenceText(hours: number): string {
  if (hours >= 24 && hours % 24 === 0) {
    const days = hours / 24;
    return days === 1 ? "once a day" : `every ${days} days`;
  }
  return hours === 1 ? "every hour" : `every ${hours} hours`;
}

/** The note under a toggle: who pays and roughly how much. */
export function costNote(source: SourceCost & { label: string; source?: string }): string {
  if (!source.paid) {
    return `Free: reads ${source.label}'s public listings ${cadenceText(source.cadence_hours)}. No Apify key needed.`;
  }
  const indeed = source.source === "indeed";
  return (
    `Runs on your own Apify key and costs money: at most about ${usd(source.estimated_run_usd)} a run ` +
    // Indeed's date filter has no memory of what was returned: it is not "only new jobs".
    (indeed ? "" : "(usually much less: only new jobs are paid for), ") +
    `${cadenceText(source.cadence_hours)}, at most about ${usd(source.estimated_monthly_usd)} a month. ` +
    "It counts toward your monthly spend cap." +
    (indeed ? ` ${INDEED_NOTE}` : "")
  );
}

export const HIT_LIMIT_NOTE =
  "The last run reached its limit; the next run continues with the rest.";
export const INDEED_HIT_LIMIT_NOTE =
  "The last run reached its limit; some jobs may be missing. The next run reads up to 300 jobs, and if even that is reached, narrow your role titles.";
export const INDEED_NOTE =
  "Indeed's date filter has no memory, so each run re-reads the last day or three (repeats are not stored twice). A run reads up to 100 jobs; the first read, and the run after one that reached its limit, read up to 300 (about $0.03).";
export const PARTIAL_READ_NOTE =
  "The last read was partial; some jobs may be missing until the next read.";

/** The note when a source's last run returned as many jobs as it was allowed to (Naukri and
 * Wellfound pick up where it stopped: their actors remember what they returned), or Unstop's
 * last read did not reach every page. */
export function hitLimitNote(source: {
  source?: string;
  enabled: boolean;
  hit_limit?: boolean | null;
}): string | null {
  if (!source.enabled || !source.hit_limit) return null;
  if (source.source === "unstop") return PARTIAL_READ_NOTE;
  return source.source === "indeed" ? INDEED_HIT_LIMIT_NOTE : HIT_LIMIT_NOTE;
}

/** Whether the "only new jobs are paid for" wording holds for every source turned on (Indeed's
 * date filter re-reads the last days, so it does not). */
export function onlyNewJobsPaid(sources: readonly { enabled: boolean; paid: boolean; source?: string }[]): boolean {
  return sources.filter((s) => s.enabled && s.paid).every((s) => s.source !== "indeed");
}

/** The line under the estimate: how it sits against the Student's monthly spend cap
 * (null cap: unknown, then the plain reminder). */
export function capNote(estimate: number, monthlyCap: number | null): string {
  if (monthlyCap === null) return "Runs count toward your monthly spend cap.";
  if (estimate > monthlyCap) {
    return `That is more than your monthly spend cap of ${usd(monthlyCap)}: runs stop when the cap is reached. Raise the cap in Settings, Apify connection, or turn a source off.`;
  }
  return `Runs count toward your monthly spend cap of ${usd(monthlyCap)}, shared with LinkedIn collection.`;
}

/** The estimated monthly cost of the paid sources turned on. */
export function monthlyEstimate(sources: readonly (SourceCost & { enabled: boolean })[]): number {
  const total = sources
    .filter((s) => s.enabled && s.paid)
    .reduce((sum, s) => sum + s.estimated_monthly_usd, 0);
  return Math.round(total * 100) / 100;
}

/** The toggle list after one source changed (server answer wins), in order. */
export function withSource<T extends { source: string }>(items: readonly T[], next: T): T[] {
  return items.map((item) => (item.source === next.source ? next : item));
}

const REFUSALS: Record<string, string> = {
  no_key: "Connect your Apify account first (Settings, Apify connection): this source runs on your key.",
  no_consent:
    "Agree to provider runs first (Settings, Consent): this source runs on your key.",
};

/** The message for a refused "turn on" (409 with ``reason``). */
export function refusalMessage(reason: string | undefined): string {
  return (reason && REFUSALS[reason]) || "Could not turn this source on. Try again.";
}

const LAST_ERRORS: Record<string, string> = {
  no_key: "Skipped: connect your Apify account (Settings, Apify connection).",
  no_consent: "Skipped: agree to provider runs (Settings, Consent).",
  cooldown: "Waiting: your last run was too recent. It runs again at the next check.",
  in_progress: "Waiting: another of your runs is still going. It runs again at the next check.",
  source_disabled: "Paused for everyone for now: this source is turned off on CareerLaunch.",
  paused: "Skipped: your Apify connection is paused. Check it in Settings, Apify connection.",
  disabled: "Paused for everyone for now: collection is turned off on CareerLaunch.",
  monthly_cap: "Skipped: your monthly spend cap is reached.",
  run_cap: "Skipped: a run would cost more than your per-run cap.",
  charge_below_minimum:
    "Apify refused the run's cost cap as below the actor's minimum. Paused for a week.",
  key_invalid: "Your Apify key was rejected. Reconnect it in Settings.",
  exhausted: "Your Apify credit is used up for this month.",
  no_preferences: "Add role titles in Preferences so a run knows what to search.",
};

/** One line about the latest run, or null when there is nothing to say. */
export function lastRunLine(
  source: { last_status: string | null; last_error: string | null; last_run_at: string | null },
  locale = "en-GB",
): string | null {
  if (source.last_error && (source.last_status === "failed" || source.last_status === "refused")) {
    return LAST_ERRORS[source.last_error] ?? `The last run did not finish (${source.last_error}).`;
  }
  if (!source.last_run_at) return null;
  const at = Date.parse(source.last_run_at);
  if (Number.isNaN(at)) return null;
  const when = new Intl.DateTimeFormat(locale, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Kolkata",
  }).format(at);
  return `Last checked ${when}.`;
}
