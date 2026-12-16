// How old a Listing is, and whether it is new since the Student's last feed visit or closes
// soon (spec-feed-ux). Pure: the caller passes "now". Days are calendar days in India
// (Asia/Kolkata, UTC+5:30, no daylight saving), the same day the API expires deadlines on, so
// "yesterday" and "Closes today" do not depend on the browser's time zone.

import type { ListingOut } from "../api/types.gen.ts";

/** Older than this many days: "Posted 30+ days ago, may be closed". */
export const OLD_POSTING_DAYS = 30;
/** A deadline within this many days: "Closes in N days". */
export const CLOSES_SOON_DAYS = 7;

const DAY_MS = 24 * 60 * 60 * 1000;
/** India's offset from UTC (no daylight saving). */
const IST_OFFSET_MS = (5 * 60 + 30) * 60 * 1000;

type Dated = Pick<ListingOut, "posted_at" | "first_seen_at">;

function parse(value: string | null | undefined): number | null {
  if (!value) return null;
  const at = Date.parse(value);
  return Number.isNaN(at) ? null : at;
}

/** The calendar day in India of an instant, as a day number (days since 1970-01-01 IST). */
export function istDay(at: number): number {
  return Math.floor((at + IST_OFFSET_MS) / DAY_MS);
}

/** The day number of a "YYYY-MM-DD" date (a calendar day, no time). */
function dateDay(value: string): number | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const [y, m, d] = value.split("-").map(Number);
  return Math.floor(Date.UTC(y, m - 1, d) / DAY_MS);
}

/** The date the age is read from: the posting date, else when CareerLaunch first saw it. */
export function ageBasis(listing: Dated): { at: number; posted: boolean } | null {
  const posted = parse(listing.posted_at);
  if (posted !== null) return { at: posted, posted: true };
  const seen = parse(listing.first_seen_at);
  return seen === null ? null : { at: seen, posted: false };
}

/** Calendar days in India between ``at`` and ``now`` (never negative): an instant late
 * yesterday is 1 day ago even when fewer than 24 hours have passed. */
export function daysAgo(at: number, now: number): number {
  return Math.max(0, istDay(now) - istDay(at));
}

/** A year, for ages (spec-fresher-polish: from 12 months on an age is in years). */
const YEAR_DAYS = 365;

/** "today", "yesterday", "3 days ago", "2 weeks ago", "3 months ago", "1 year ago",
 * "7 years ago". */
export function relativeDays(days: number): string {
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 14) return `${days} days ago`;
  if (days < 60) return `${Math.floor(days / 7)} weeks ago`;
  if (days < YEAR_DAYS) return `${Math.min(11, Math.floor(days / 30))} months ago`;
  const years = Math.floor(days / YEAR_DAYS);
  return years === 1 ? "1 year ago" : `${years} years ago`;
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

/** The old-posting flag: "Posted 30+ days ago, may be closed", or "Seen ..." when the
 * source gives no posting date (the age is then when CareerLaunch first saw it). */
export function oldPostingLabel(listing: Dated): string {
  const posted = parse(listing.posted_at) !== null;
  return `${posted ? "Posted" : "Seen"} ${OLD_POSTING_DAYS}+ days ago, may be closed`;
}

export const OLD_POSTING_HINT = "Check the source before applying.";

type NewDated = Pick<ListingOut, "first_seen_at"> & { first_scored_at?: string | null };

/** New since the visit baseline (``new_since`` from the feed): the later of when it was first
 * collected and first scored for the Student is after it (the API's
 * ``GREATEST(first_seen_at, first_scored_at)``). */
export function isNewSince(listing: NewDated, newSince: string | null | undefined): boolean {
  const since = parse(newSince);
  const seen = parse(listing.first_seen_at);
  if (since === null || seen === null) return false;
  const scored = parse(listing.first_scored_at);
  return Math.max(seen, scored ?? seen) > since;
}

/** "Closes today" / "Closes tomorrow" / "Closes in N days" when the deadline is within
 * :data:`CLOSES_SOON_DAYS` days of today in India (a past deadline gives null: the API hides
 * expired jobs). */
export function closesSoonLabel(deadline: string | null | undefined, now: number): string | null {
  if (!deadline) return null;
  const day = dateDay(deadline);
  if (day === null) return null;
  const days = day - istDay(now);
  if (days < 0 || days > CLOSES_SOON_DAYS) return null;
  if (days === 0) return "Closes today";
  if (days === 1) return "Closes tomorrow";
  return `Closes in ${days} days`;
}

/** "1 new since your last visit" / "5 new since your last visit". */
export function newSinceMessage(count: number): string {
  return `${count} new since your last visit`;
}
