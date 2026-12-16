// Display rules for Listings (pure, so they can be unit tested with node --test).
// Relative imports: node --test erases type-only imports and cannot resolve the "@/" alias.
import type { ListingOut } from "../api/types.gen.ts";
import { LISTINGS_PATH } from "./auth-paths.ts";

export { LISTINGS_PATH };

export function listingPath(id: string): string {
  return `${LISTINGS_PATH}/${encodeURIComponent(id)}`;
}

export const NOT_AFFILIATED_NOTICE = "CareerLaunch is not affiliated with LinkedIn or any job board.";
export const LISTINGS_EMPTY_MESSAGE = "No Listings yet — new ones arrive as collection runs.";

/** The Source of Listings a Student added by hand (Epic 4): no job board to credit. */
export const MANUAL_SOURCE = "manual";

/** Company career boards read through their ATS's public job-board API (the API's
 * `kind: "ats"` Sources). */
export const ATS_SOURCES: readonly string[] = [
  "greenhouse",
  "lever",
  "ashby",
  "smartrecruiters",
  "workable",
];
/** Remote-job aggregators (`kind: "aggregator"`): their terms ask for a visible, followed
 * link back to the job on their site, and for their name as the source. */
export const AGGREGATOR_SOURCES: readonly string[] = ["remoteok", "himalayas", "jobicy"];

/** spec-personal-sources: Sources a Student turns on for their own search (Settings, Job
 * sources). Their Listings are private to that Student. */
export const PERSONAL_SOURCES: readonly string[] = ["naukri", "wellfound", "indeed", "unstop"];
/** The sites of the personal Sources: an Apply link there says "Apply on Naukri". */
const PERSONAL_SITES: Record<string, string> = {
  naukri: "naukri.com",
  wellfound: "wellfound.com",
  indeed: "indeed.com",
  unstop: "unstop.com",
};
/** Added to the Source line of a personal Source's Listing. */
export const ONLY_YOU = "only you see this";

export type SourceKind = "ats" | "aggregator" | "linkedin" | "personal" | "manual";

export function sourceKind(source: string): SourceKind {
  if (ATS_SOURCES.includes(source)) return "ats";
  if (AGGREGATOR_SOURCES.includes(source)) return "aggregator";
  if (PERSONAL_SOURCES.includes(source)) return "personal";
  return source === MANUAL_SOURCE ? "manual" : "linkedin";
}

type Attributed = Pick<ListingOut, "source" | "source_label"> & {
  company?: ListingOut["company"];
};

/**
 * "via LinkedIn" attribution for a Listing's Source; "via Greenhouse · Stripe careers" for a
 * company career board; null for a manual Listing.
 */
export function sourceAttribution(listing: Attributed): string | null {
  if (listing.source === MANUAL_SOURCE) return null;
  const company = listing.company?.trim();
  if (sourceKind(listing.source) === "ats" && company) {
    return `via ${listing.source_label} · ${company} careers`;
  }
  if (sourceKind(listing.source) === "personal") return `via ${listing.source_label} · ${ONLY_YOU}`;
  return `via ${listing.source_label}`;
}

/**
 * The attribution link of an aggregator Listing: the job's own page on the aggregator (Remote
 * OK, Himalayas, Jobicy require a visible link back), as the API gives it in
 * `attribution_url`. Null for every other Source.
 */
export function attributionHref(
  listing: Pick<ListingOut, "source"> & { attribution_url?: string | null },
): string | null {
  return sourceKind(listing.source) === "aggregator" ? safeExternalUrl(listing.attribution_url) : null;
}

/** The `rel` of an outbound link we do not vouch for: no handle, no referrer, no follow. */
export const UNTRUSTED_REL = "noopener noreferrer nofollow";
/** The `rel` of an aggregator's own attribution link: their terms ask for a FOLLOWED link
 * back (Remote OK: "with follow, and without nofollow"). */
export const ATTRIBUTION_REL = "noopener";

type Linked = Pick<ListingOut, "source" | "source_label"> & {
  url?: string | null;
  attribution_url?: string | null;
};

function sameHost(a: string, b: string): boolean {
  return new URL(a).hostname === new URL(b).hostname;
}

/**
 * The `rel` of a Listing's link to `href`. Only a link to the aggregator's own site (its
 * attribution link, or an Apply link that IS its job page, like Remote OK's) is followed;
 * every other outbound link, including an aggregator's Apply link to the company's site
 * (Himalayas), gets `noopener noreferrer nofollow`.
 */
export function outboundRel(
  listing: Pick<ListingOut, "source"> & { attribution_url?: string | null },
  href: string | null = null,
): string {
  const attribution = attributionHref(listing);
  if (!attribution) return UNTRUSTED_REL;
  const target = href ?? attribution;
  return sameHost(target, attribution) ? ATTRIBUTION_REL : UNTRUSTED_REL;
}

/** Both outbound links of a Listing, ready to render: the Source line (a link only for an
 * aggregator) and Apply (only for a safe http(s) URL). */
export function outboundLinks(listing: Linked): {
  badge: { href: string; rel: string } | null;
  apply: { href: string; rel: string; label: string } | null;
} {
  const badge = attributionHref(listing);
  const apply = safeExternalUrl(listing.url);
  return {
    badge: badge ? { href: badge, rel: outboundRel(listing, badge) } : null,
    apply: apply ? { href: apply, rel: outboundRel(listing, apply), label: applyLabel(listing) } : null,
  };
}

/** Shown instead of "via <Source>" on a job the Student added from another site (Story 4.3). */
export const ADDED_BY_YOU = "Added by you";

/** The Source line of a Listing: "via LinkedIn", or "Added by you" for a manual Listing. */
export function sourceLine(listing: Attributed): string {
  return sourceAttribution(listing) ?? ADDED_BY_YOU;
}

/** "Apply on LinkedIn", "Apply on company site" for a career board (or an aggregator job whose
 * Apply link goes to the company, like Himalayas'), or plain "Apply" for a manual Listing. */
export function applyLabel(listing: Linked): string {
  const kind = sourceKind(listing.source);
  if (kind === "manual") return "Apply";
  if (kind === "ats") return "Apply on company site";
  if (kind === "personal") {
    const apply = safeExternalUrl(listing.url);
    const site = PERSONAL_SITES[listing.source];
    if (apply && site) {
      const host = new URL(apply).hostname;
      if (host !== site && !host.endsWith(`.${site}`)) return "Apply on company site";
    }
  }
  if (kind === "aggregator") {
    const apply = safeExternalUrl(listing.url);
    const attribution = attributionHref(listing);
    if (apply && (!attribution || !sameHost(apply, attribution))) return "Apply on company site";
  }
  return `Apply on ${listing.source_label}`;
}

/** The pay as the Source states it ("3-5 Lacs PA", "₹25,000/month"), or null. Shown as
 * given, never parsed. */
export function salaryText(listing: { salary?: string | null }): string | null {
  const text = listing.salary?.trim();
  return text ? text : null;
}

/** spec-indeed-source: neutral notes shown beside the pay (never advice). */
export const FLAG_NOTES: Record<string, string> = {
  low_pay: "Low pay: under ₹10,000 a month",
  bond: "Mentions a service bond: check the terms",
};

/** The notes for a Listing's `flags`, in the API's order; unknown flags are skipped. */
export function flagNotes(listing: { flags?: readonly string[] | null }): string[] {
  return (listing.flags ?? []).flatMap((flag) => (FLAG_NOTES[flag] ? [FLAG_NOTES[flag]] : []));
}

/** Company · location · job type, skipping the parts the Source did not give. */
export function listingMeta(listing: Pick<ListingOut, "company" | "location" | "job_type">): string {
  return [listing.company, listing.location, formatJobType(listing.job_type)]
    .filter((part): part is string => Boolean(part && part.trim()))
    .join(" · ");
}

/** "Internship", "Full-time", or null when the Source did not say. */
export function formatJobType(jobType: ListingOut["job_type"]): string | null {
  if (jobType === "internship") return "Internship";
  if (jobType === "full_time") return "Full-time";
  if (jobType === "contract") return "Contract";
  return null;
}

const DATE_FORMAT: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", year: "numeric" };

/**
 * A calendar date ("2026-12-15", a deadline) as "15 Dec 2026". Formatted in UTC so the day
 * never shifts with the viewer's time zone. Null for a missing or malformed value.
 */
export function formatDate(value: string | null | undefined, locale = "en-GB"): string | null {
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return null;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  if (Number.isNaN(date.getTime()) || date.getUTCDate() !== Number(match[3])) return null;
  return date.toLocaleDateString(locale, { ...DATE_FORMAT, timeZone: "UTC" });
}

/** A timestamp (posted date) as a date in the viewer's time zone (or ``timeZone``). */
export function formatTimestampDate(
  value: string | null | undefined,
  locale = "en-GB",
  timeZone?: string,
): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(locale, { ...DATE_FORMAT, timeZone });
}

/** "Posted 1 Nov 2026 · Apply by 15 Dec 2026" (each part only when known). */
export function listingDates(
  listing: Pick<ListingOut, "posted_at" | "deadline">,
  locale = "en-GB",
  timeZone?: string,
): string | null {
  const parts: string[] = [];
  const posted = formatTimestampDate(listing.posted_at, locale, timeZone);
  const deadline = formatDate(listing.deadline, locale);
  if (posted) parts.push(`Posted ${posted}`);
  if (deadline) parts.push(`Apply by ${deadline}`);
  return parts.length ? parts.join(" · ") : null;
}

/**
 * The Listing's source URL when it is a safe absolute http(s) link, else null (then no
 * "Apply" link is rendered). The server only stores http(s) URLs; this is defence in depth
 * against `javascript:` and similar schemes.
 */
export function safeExternalUrl(url: string | null | undefined): string | null {
  if (!url || /[\u0000-\u001f\u007f\s\\]/.test(url)) return null;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    if (!parsed.hostname) return null;
    return parsed.href;
  } catch {
    return null;
  }
}

/** Newest first, as the API returns them; merges a further page without duplicates. */
export function mergeListingPages(current: ListingOut[], next: ListingOut[]): ListingOut[] {
  const seen = new Set(current.map((l) => l.id));
  return [...current, ...next.filter((l) => !seen.has(l.id))];
}

// ---------------------------------------------------------------- keyword search (Story 2.6)

/** The search rules, mirroring the API (`listings.service.search`). */
export const SEARCH_MAX_QUERY_CHARS = 100;
export const SEARCH_MIN_QUERY_CHARS = 2;
export const SEARCH_MAX_TOKENS = 8;
export const SEARCH_MAX_TOKEN_CHARS = 40;
export const SEARCH_PAGE_SIZE = 20;
export const SEARCH_INVALID_MESSAGE = `Enter at least ${SEARCH_MIN_QUERY_CHARS} letters or digits to search for (at most ${SEARCH_MAX_QUERY_CHARS} characters).`;

/**
 * The word tokens the API will search for: Unicode-normalised (NFKC), lower-cased, split on
 * anything that is not a letter or a digit; at most 8 tokens of at most 40 characters.
 */
export function searchTokens(query: string): string[] {
  return query
    .normalize("NFKC")
    .toLowerCase()
    .split(/[^\p{L}\p{N}]+/u)
    .filter((word) => word.length > 0)
    .slice(0, SEARCH_MAX_TOKENS)
    .map((word) => Array.from(word).slice(0, SEARCH_MAX_TOKEN_CHARS).join(""));
}

export type SearchQuery = { ok: true; query: string } | { ok: false; message: string };

/**
 * Checks what a Student typed with the API's rules. `query` is the trimmed text to send and
 * to put in the URL; an empty, one-character, symbols-only or over-long query is not ok.
 */
export function checkSearchQuery(raw: string | null | undefined): SearchQuery {
  const query = (raw ?? "").trim();
  const usable = searchTokens(query).join(" ");
  if (
    Array.from(query).length > SEARCH_MAX_QUERY_CHARS ||
    Array.from(usable).length < SEARCH_MIN_QUERY_CHARS
  ) {
    return { ok: false, message: SEARCH_INVALID_MESSAGE };
  }
  return { ok: true, query };
}

/** The `q` URL parameter as a plain trimmed string ("" when absent; the first when repeated). */
export function queryFromParam(value: string | string[] | null | undefined): string {
  const first = Array.isArray(value) ? value[0] : value;
  return (first ?? "").trim();
}

/** The Listings page for a search; the plain browse page when the query is empty. */
export function searchHref(query: string): string {
  const q = query.trim();
  return q ? `${LISTINGS_PATH}?q=${encodeURIComponent(q)}` : LISTINGS_PATH;
}

/** Shown when a search finds nothing. The query is untrusted: render the result as text. */
export function searchEmptyMessage(query: string): string {
  return `No Listings match “${query}”. Try fewer or broader terms, or check the spelling.`;
}

/** Announced to screen readers when search results arrive or grow: "20 Listings shown, more available". */
export function resultCountMessage(count: number, more: boolean): string {
  const noun = count === 1 ? "Listing" : "Listings";
  return `${count} ${noun} shown${more ? ", more available" : ""}.`;
}
