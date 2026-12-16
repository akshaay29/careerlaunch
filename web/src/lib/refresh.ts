// Rules for the feed's "Refresh now" button (pure, so they can be unit tested with node --test).
// Relative imports: node --test erases type-only imports and cannot resolve the "@/" alias.
import type {
  RefreshPlan,
  RefreshPlanSource,
  RefreshSourceStatus,
  RefreshStatus,
} from "../api/types.gen.ts";
import { FEED_PATH } from "./auth-paths.ts";
import { SETTINGS_PREFERENCES_PATH } from "./preferences.ts";
import { SETTINGS_PROVIDER_KEY_PATH, providerKeyConsentHref } from "./provider-key.ts";

export type RefreshState = RefreshStatus["state"];

/** How often the status is polled while a run is in flight, and the waits after failed polls. */
export const REFRESH_POLL_MS = 3000;
export const REFRESH_BACKOFF_MS: readonly number[] = [3000, 6000, 12000, 30000];
/** Polling slows down while a run stays in one state: 10 s after a minute, 30 s after 5. */
export const REFRESH_SLOW_AFTER_MS = 60_000;
export const REFRESH_SLOW_POLL_MS = 10_000;
export const REFRESH_SLOWER_AFTER_MS = 5 * 60_000;
export const REFRESH_SLOWER_POLL_MS = 30_000;
/** Failed status reads in a row (other than 401/403) before automatic polling stops. */
export const MAX_STATUS_FAILURES = 3;
/** How often the cooldown countdown is redrawn. */
export const COUNTDOWN_TICK_MS = 30_000;

/** The spend caps section of the Apify connection page (`id="spend-caps"`). */
export const SPEND_CAPS_HREF = `${SETTINGS_PROVIDER_KEY_PATH}#spend-caps`;

export const REFRESH_LABEL = "Refresh now";
export const REFRESH_START_FAILED_MESSAGE = "Could not start a refresh. Try again.";
export const REFRESH_SIGNED_OUT_MESSAGE = "Your session has ended. Log in again to refresh.";
export const REFRESH_CHECK_FAILED_MESSAGE = "Couldn't check refresh status.";
export const REFRESH_RETRY_LABEL = "Retry";

/** Whether a run is still going: queued, searching or adding its Listings. */
export function isInFlight(state: RefreshState): boolean {
  return state === "queued" || state === "running" || state === "ingesting";
}

/** The wait before the next status poll after `failures` failed polls in a row. */
export function nextPollDelay(failures: number): number {
  if (failures <= 0) return REFRESH_POLL_MS;
  return REFRESH_BACKOFF_MS[Math.min(failures, REFRESH_BACKOFF_MS.length) - 1];
}

/** The wait before the next poll of a run in flight that has been in its state for `ms`. */
export function inFlightPollDelay(ms: number): number {
  if (!(ms >= REFRESH_SLOW_AFTER_MS)) return REFRESH_POLL_MS;
  return ms >= REFRESH_SLOWER_AFTER_MS ? REFRESH_SLOWER_POLL_MS : REFRESH_SLOW_POLL_MS;
}

/** Since when the followed run has been in its current state (`key` is run id + state). */
export type StateClock = { key: string | null; since: number };
export const NO_STATE: StateClock = { key: null, since: 0 };

/** The clock after a status read at `now`: restarted when the run or its state changed. */
export function trackState(
  prev: StateClock,
  status: Pick<RefreshStatus, "state" | "run_id">,
  now: number,
): StateClock {
  const key = `${status.run_id ?? ""}:${status.state}`;
  return prev.key === key ? prev : { key, since: now };
}

/** What to do after a failed status read (`failures` counts this one). */
export type StatusFailure =
  | { kind: "signed_out" }
  | { kind: "gave_up" }
  | { kind: "retry"; delay: number };

export function statusFailure(httpStatus: number | undefined, failures: number): StatusFailure {
  if (httpStatus === 401 || httpStatus === 403) return { kind: "signed_out" };
  if (failures >= MAX_STATUS_FAILURES) return { kind: "gave_up" };
  return { kind: "retry", delay: nextPollDelay(failures) };
}

/**
 * Numbers every status request so only the newest one's answer is used: an older answer
 * (overtaken by a later read or by a press of the button) is dropped, so it can never
 * overwrite a newer status or end the following of a run.
 */
export class RequestSequence {
  private issued = 0;

  /** A new request's number; every earlier one is now stale. */
  next(): number {
    this.issued += 1;
    return this.issued;
  }

  /** Whether request `n` is still the newest. */
  isLatest(n: number): boolean {
    return n === this.issued;
  }
}

/** "1 Listing" / "23 Listings". */
function listings(n: number): string {
  return `${n} Listing${n === 1 ? "" : "s"}`;
}

/** The success line (and toast) once a run is done. */
export function doneMessage(added: number | null | undefined): string {
  const n = added ?? 0;
  return n === 0
    ? "Done — no new Listings this time."
    : `Done — ${listings(n)} collected.`;
}

const FAILURES: Record<string, string> = {
  key_invalid: "Apify rejected your token.",
  rejected: "Apify refused the run.",
  unavailable: "Apify could not be reached.",
  start_unknown: "the start could not be confirmed.",
  key_unreadable: "your saved token can't be read. Re-enter it.",
  credentials_unavailable: "tokens are temporarily unavailable.",
  no_key: "no Apify token is saved.",
  no_usable_key: "none of your Apify keys can run right now.",
  timeout: "it took longer than 3 hours.",
  timed_out: "it timed out on Apify.",
  aborted: "it was aborted on Apify.",
  failed: "the Apify run failed.",
  no_dataset: "Apify returned no results.",
  poll_exhausted: "we stopped checking on the run.",
  oversized: "Apify returned too much data.",
  bad_input: "the search could not be built.",
  start_error: "it could not be started.",
  read_failed: "the site could not be read.",
  read_stalled: "the read did not finish.",
};

/** The error line (and toast) for a failed run. */
export function failureMessage(reason: string | null | undefined): string {
  const why = (reason && FAILURES[reason]) || null;
  return why ? `Refresh failed: ${why}` : "Refresh failed. Try again later.";
}

/** The live progress line for a run, or null when there is nothing to say. */
export function progressLabel(
  status: Pick<RefreshStatus, "state" | "added" | "reason">,
): string | null {
  switch (status.state) {
    case "queued":
      return "Starting…";
    case "running":
      return "Searching LinkedIn…";
    case "ingesting":
      return "Adding Listings…";
    case "succeeded":
      return doneMessage(status.added);
    case "failed":
      return failureMessage(status.reason);
    default:
      return null;
  }
}

/** "3 h 12 m", "4 h 0 m", "45 m", or "less than a minute" (minutes rounded up). */
export function formatCountdown(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 60_000) return "less than a minute";
  const minutes = Math.ceil(ms / 60_000);
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h === 0 ? `${m} m` : `${h} h ${m} m`;
}

/** Milliseconds from `now` until an ISO time (0 when past, unparseable or missing). */
export function msUntil(iso: string | null | undefined, now: number): number {
  if (!iso) return 0;
  const at = Date.parse(iso);
  return Number.isFinite(at) ? Math.max(0, at - now) : 0;
}

export type RefreshAction = { label: string; href: string };
export type RefreshBlock = { message: string; action: RefreshAction | null };

const CONNECT: RefreshAction = { label: "Connect Apify", href: SETTINGS_PROVIDER_KEY_PATH };
const CAPS: RefreshAction = { label: "Spend caps", href: SPEND_CAPS_HREF };

const BLOCKS: Record<string, RefreshBlock> = {
  in_progress: { message: "A collection is running.", action: null },
  no_key: { message: "Connect Apify to collect fresh jobs.", action: CONNECT },
  no_usable_key: {
    message: "None of your Apify keys can run right now.",
    action: { label: "Apify keys", href: SETTINGS_PROVIDER_KEY_PATH },
  },
  no_consent: {
    message: "Turn on consent for provider runs to collect.",
    action: { label: "Review consent", href: providerKeyConsentHref(FEED_PATH) },
  },
  no_preferences: {
    message: "Add role titles to your Preferences to collect.",
    action: { label: "Preferences", href: SETTINGS_PREFERENCES_PATH },
  },
  paused: {
    message: "Collection is paused for your account.",
    action: { label: "Apify connection", href: SETTINGS_PROVIDER_KEY_PATH },
  },
  exhausted: {
    message: "Your Apify credit is used up for this billing cycle.",
    action: { label: "Apify connection", href: SETTINGS_PROVIDER_KEY_PATH },
  },
  run_cap: { message: "A run's estimate is above your per-run cap.", action: CAPS },
  monthly_cap: { message: "A run would pass your monthly spend cap.", action: CAPS },
  platform_cap: { message: "The platform's monthly limit is reached.", action: null },
  disabled: { message: "Collection is switched off right now.", action: null },
  source_disabled: { message: "LinkedIn collection is switched off right now.", action: null },
  source_off: { message: "That source is turned off in Settings.", action: null },
  no_actor: { message: "Collection is not set up yet.", action: null },
};

/**
 * Why the button is disabled, and what to do about it: `cooldown` counts down to
 * `nextAllowedAt` ("Next refresh in 3 h 12 m"); unknown reasons get a generic line.
 */
export function blockInfo(
  reason: string | null | undefined,
  nextAllowedAt: string | null | undefined,
  now: number,
): RefreshBlock | null {
  if (!reason) return null;
  if (reason === "cooldown") {
    return {
      message: `Next refresh in ${formatCountdown(msUntil(nextAllowedAt, now))}`,
      action: null,
    };
  }
  return BLOCKS[reason] ?? { message: "A refresh can't start right now.", action: null };
}

/** The `reason` of a refused POST's problem body (409 / 429), or null. */
export function problemReason(body: unknown): string | null {
  if (body && typeof body === "object" && "reason" in body) {
    const reason = (body as { reason: unknown }).reason;
    return typeof reason === "string" ? reason : null;
  }
  return null;
}

/** The toast for a refused POST: the block's message (with the cooldown countdown). */
export function refusalMessage(body: unknown, now: number): string {
  const reason = problemReason(body);
  const next =
    body && typeof body === "object" && "next_allowed_at" in body
      ? String((body as { next_allowed_at: unknown }).next_allowed_at ?? "")
      : null;
  return blockInfo(reason, next, now)?.message ?? REFRESH_START_FAILED_MESSAGE;
}

// --------------------------------------------------------------------------- every source (spec-refresh-incremental)

/** "$0.20"; a tiny positive amount is "less than $0.01", and nothing is "free". */
export function usdText(usd: number): string {
  if (!(usd > 0)) return "free";
  return usd < 0.01 ? "less than $0.01" : `$${usd.toFixed(2)}`;
}

/** "40 min ago" / "3 h ago" for when a skipped source last ran (null when unknown). */
function agoText(iso: string | null | undefined, now: number): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return null;
  const minutes = Math.max(0, Math.floor((now - at) / 60_000));
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours} h ago` : `${Math.floor(hours / 24)} d ago`;
}

const SKIP_REASONS: Record<string, string> = {
  in_progress: "it is already running",
  monthly_cap: "it would pass your monthly spend cap",
  run_cap: "its estimate is above your per-run cap",
  platform_cap: "the platform's monthly limit is reached",
  no_key: "no Apify token is saved",
  no_usable_key: "none of your Apify keys can run right now",
  no_consent: "consent for provider runs is off",
  no_preferences: "no role titles in your Preferences",
  source_off: "it is turned off",
  paused: "collection is paused for your account",
  exhausted: "your Apify credit is used up",
  disabled: "collection is switched off right now",
  source_disabled: "collection is switched off right now",
  no_actor: "collection is not set up yet",
};

/** Why a source was left out of a refresh: "Naukri ran 40 min ago; skipped" for a cooldown,
 * "Wellfound skipped: it would pass your monthly spend cap" otherwise. */
export function skipText(
  line: Pick<RefreshSourceStatus | RefreshPlanSource, "label" | "reason" | "ran_at">,
  now: number,
): string {
  if (line.reason === "cooldown") {
    const ago = agoText(line.ran_at, now);
    return ago ? `${line.label} ran ${ago}; skipped` : `${line.label} ran recently; skipped`;
  }
  const why = (line.reason && SKIP_REASONS[line.reason]) || "it can't run right now";
  return `${line.label} skipped: ${why}`;
}

/** One source's line in a refresh's status ("Naukri: 12 Listings collected"). */
export function sourceLine(line: RefreshSourceStatus, now: number): string {
  switch (line.state) {
    case "waiting":
      return `${line.label}: waiting…`;
    case "queued":
      return `${line.label}: starting…`;
    case "running":
      return `${line.label}: searching…`;
    case "ingesting":
      return `${line.label}: adding Listings…`;
    case "succeeded": {
      const n = line.added ?? 0;
      return n === 0
        ? `${line.label}: no new Listings`
        : `${line.label}: ${listings(n)} collected`;
    }
    case "failed": {
      const why = (line.reason && FAILURES[line.reason]) || null;
      return why ? `${line.label} failed: ${why}` : `${line.label} failed.`;
    }
    default:
      return `${skipText(line, now)}.`;
  }
}

/** Whether the status describes a refresh of more than one source (so it gets a line each). */
export function hasSourceLines(status: Pick<RefreshStatus, "sources"> | null | undefined): boolean {
  return (status?.sources?.length ?? 0) > 1;
}

/** What a click would do, before it: "Starts LinkedIn (about $0.20), Naukri (up to $0.05).
 * About $0.25 in total; $1.50 left this month. Wellfound skipped: ...". Null when no source
 * would start. */
export function planText(plan: RefreshPlan | null | undefined, now: number): string | null {
  if (!plan) return null;
  const starting = plan.sources.filter((s) => s.will_run);
  if (starting.length === 0) return null;
  // With more than one usable key the line says which key each source starts on and that the
  // budget is the keys' together.
  const pooled = (plan.usable_keys ?? 0) > 1;
  const parts = starting.map((s) => {
    const on = pooled && s.key_label ? ` on ${s.key_label}` : "";
    if (!(s.usd > 0)) return `${s.label} (free)`;
    return `${s.label} (${s.up_to ? "up to" : "about"} ${usdText(s.usd)}${on})`;
  });
  let text = `Starts ${parts.join(", ")}.`;
  const left = `${usdText(plan.budget_left_usd).replace(/^free$/, "$0.00")} left ${pooled ? "across your keys " : ""}this month.`;
  if (plan.total_usd > 0 && starting.length > 1) {
    text += ` About ${usdText(plan.total_usd)} in total; ${left}`;
  } else if (plan.total_usd > 0) {
    text += ` ${left}`;
  }
  const skipped = plan.sources.filter((s) => !s.will_run && s.reason !== "source_off");
  for (const s of skipped) text += ` ${skipText(s, now)}.`;
  return text;
}
