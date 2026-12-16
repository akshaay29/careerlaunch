// How old a Listing is, and whether it is new since the Student's last feed visit or closes
// soon (spec-feed-ux). Pure: the caller passes "now".

import type { ListingOut } from "../api/types.gen.ts";

/** Older than this many days: "Posted 30+ days ago, may be closed". */
export const OLD_POSTING_DAYS = 30;
/** A deadline within this many days: "Closes in N days". */
export const CLOSES_SOON_DAYS = 7;

const DAY_MS = 24 * 60 * 60 * 1000;

type Dated = Pick<ListingOut, "posted_at" | "first_seen_at">;

function parse(value: string | null | undefined): number | null {
  if (!value) return null;
  const at = Date.parse(value);
  return Number.isNaN(at) ? null : at;
}

/** The date the age is read from: the posting date, else when CareerLaunch first saw it. */
export function ageBasis(listing: Dated): { at: number; posted: boolean } | null {
  const posted = parse(listing.posted_at);
  if (posted !== null) return { at: posted, posted: true };
  const seen = parse(listing.first_seen_at);
  return seen === null ? null : { at: seen, posted: false };
}

/** Whole days between ``at`` and ``now`` (never negative). */
export function daysAgo(at: number, now: number): number {
  return Math.max(0, Math.floor((now - at) / DAY_MS));
}

/** "today", "yesterday", "3 days ago", "2 weeks ago", "3 months ago". */
export function relativeDays(days: number): string {
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  if (days < 60) return `${Math.floor(days / 7)} weeks ago`;
  return `${Math.floor(days / 30)} months ago`;
}

/** "Posted 3 days ago" or "Seen 3 days ago" (no posting date); null without a date. */
export function ageLabel(listing: Dated, now: number): string | null {
  const basis = ageBasis(listing);
  if (!basis) return null;
  return `${basis.posted ? "Posted" : "Seen"} ${relativeDays(daysAgo(basis.at, now))}`;
}

/** Posted (or first seen) more than :data:`OLD_POSTING_DAYS` days ago. */
export function isOldPosting(listing: Dated, now: number): boolean {
  const basis = ageBasis(listing);
  return basis !== null && daysAgo(basis.at, now) > OLD_POSTING_DAYS;
}

export const OLD_POSTING_LABEL = `Posted ${OLD_POSTING_DAYS}+ days ago`;
export const OLD_POSTING_HINT = "It may be closed. Check the source before applying.";

/** First collected after the visit baseline (``new_since`` from the feed). */
export function isNewSince(listing: Pick<ListingOut, "first_seen_at">, newSince: string | null | undefined): boolean {
  const since = parse(newSince);
  const seen = parse(listing.first_seen_at);
  return since !== null && seen !== null && seen > since;
}

/** "Closes today" / "Closes tomorrow" / "Closes in N days" when the deadline is within
 * :data:`CLOSES_SOON_DAYS` days (a past deadline gives null: the API hides expired jobs). */
export function closesSoonLabel(deadline: string | null | undefined, now: number): string | null {
  if (!deadline || !/^\d{4}-\d{2}-\d{2}$/.test(deadline)) return null;
  const [y, m, d] = deadline.split("-").map(Number);
  const today = new Date(now);
  const start = Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate());
  const days = Math.round((Date.UTC(y, m - 1, d) - start) / DAY_MS);
  if (days < 0 || days > CLOSES_SOON_DAYS) return null;
  if (days === 0) return "Closes today";
  if (days === 1) return "Closes tomorrow";
  return `Closes in ${days} days`;
}

/** "1 new since your last visit" / "5 new since your last visit". */
export function newSinceMessage(count: number): string {
  return `${count} new since your last visit`;
}
