// "Not interested" and Settings → Hidden jobs (spec-fresher-polish). Pure, so they can be unit
// tested with node --test.

export const SETTINGS_HIDDEN_JOBS_PATH = "/settings/hidden-jobs";

export const NOT_INTERESTED_LABEL = "Not interested";
export const UNDO_LABEL = "Undo";
export const HIDDEN_MESSAGE = "Hidden from your feed.";
export const RESTORED_MESSAGE = "Back in your feed.";
export const HIDE_FAILED_MESSAGE = "Could not hide this job. Try again.";
export const UNDO_FAILED_MESSAGE = "Could not undo. Unhide it in Settings, Hidden jobs.";
export const NO_HIDDEN_JOBS_MESSAGE =
  "No hidden jobs. “Not interested” on a job hides it from your feed; it shows up here.";

type Hidden = { listing_id: string };

/** The list without one job (after Unhide), in order. */
export function withoutHidden<T extends Hidden>(items: readonly T[], listingId: string): T[] {
  return items.filter((item) => item.listing_id !== listingId);
}

/** "Acme · hidden 3 Dec 2026": the company (when known) and the day it was hidden. */
export function hiddenLine(
  item: { company: string; hidden_at: string },
  locale = "en-GB",
): string {
  const at = Date.parse(item.hidden_at);
  const day = Number.isNaN(at)
    ? null
    : new Intl.DateTimeFormat(locale, {
        day: "numeric",
        month: "short",
        year: "numeric",
        timeZone: "Asia/Kolkata",
      }).format(at);
  const parts = [item.company.trim(), day ? `hidden ${day}` : ""].filter(Boolean);
  return parts.join(" · ");
}
