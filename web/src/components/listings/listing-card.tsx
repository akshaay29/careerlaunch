import {
  Building2,
  CalendarClock,
  CalendarDays,
  Clock,
  GraduationCap,
  IndianRupee,
  MapPin,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";

import type { ListingOut } from "@/api";
import { SaveListingButton } from "@/components/tracker/save-listing-button";
import { Badge } from "@/components/ui/badge";
import {
  OLD_POSTING_HINT,
  ageLabel,
  closesSoonLabel,
  isNewSince,
  isOldPosting,
  oldPostingLabel,
} from "@/lib/listing-age";
import { EXPERIENCE_NOT_STATED, levelTags } from "@/lib/levels";
import {
  formatJobType,
  formatTimestampDate,
  listingDates,
  listingPath,
  flagNotes,
  salaryText,
} from "@/lib/listings";

import { ApplyLink, ListingAttribution } from "./listing-attribution";

/** Skill chips. Labels are plain text. */
export function SkillChips({ skills }: { skills: ListingOut["skills"] }) {
  if (skills.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" aria-label="Skills">
      {skills.map((skill) => (
        <li
          key={skill.id}
          className="rounded-md border bg-muted/60 px-2 py-0.5 text-xs text-secondary-foreground"
        >
          {skill.label}
        </li>
      ))}
    </ul>
  );
}

/** Company, location and job type, each with an icon. Plain text only. */
export function ListingMetaLine({
  listing,
}: {
  listing: Pick<ListingOut, "company" | "location" | "job_type">;
}) {
  const jobType = formatJobType(listing.job_type);
  const company = listing.company?.trim();
  const location = listing.location?.trim();
  if (!company && !location && !jobType) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-sm text-muted-foreground">
      {company ? (
        <span className="inline-flex min-w-0 items-center gap-1.5 break-words">
          <Building2 className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="sr-only">Company: </span>
          {listing.company}
        </span>
      ) : null}
      {location ? (
        <span className="inline-flex min-w-0 items-center gap-1.5 break-words">
          <MapPin className="size-3.5 shrink-0" aria-hidden="true" />
          <span className="sr-only">Location: </span>
          {listing.location}
        </span>
      ) : null}
      {jobType ? <Badge variant="outline">{jobType}</Badge> : null}
    </div>
  );
}

/**
 * The experience and batch badges ("Freshers welcome", "0–2 yrs", "2025–26 batch"), or the
 * muted "Experience not stated" tag. `compact` leaves the tag out (dashboard cards).
 */
export function LevelBadges({
  listing,
  compact = false,
}: {
  listing: Pick<ListingOut, "experience_min_years" | "experience_max_years" | "eligible_batches">;
  compact?: boolean;
}) {
  const tags = levelTags(listing);
  if (!tags.experience && !tags.batch && (compact || !tags.unstated)) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5" data-testid="listing-levels">
      {tags.experience ? (
        <Badge variant={tags.experience === "Freshers welcome" ? "success" : "info"}>
          <GraduationCap aria-hidden="true" />
          <span className="sr-only">Experience: </span>
          {tags.experience}
        </Badge>
      ) : compact ? null : (
        <Badge variant="muted">{EXPERIENCE_NOT_STATED}</Badge>
      )}
      {tags.batch ? <Badge variant="brand">{tags.batch}</Badge> : null}
    </div>
  );
}

/** spec-personal-sources: the pay as the Source states it, or nothing. */
export function SalaryLine({ salary }: { salary: string | null }) {
  if (!salary) return null;
  return (
    <p
      className="inline-flex items-center gap-1.5 text-xs text-muted-foreground"
      data-testid="listing-salary"
    >
      <IndianRupee className="size-3.5 shrink-0" aria-hidden="true" />
      <span className="sr-only">Pay: </span>
      {salary}
    </p>
  );
}

/** The pay notes (low pay, service bond): plain neutral facts under the pay. */
export function FlagNotes({ notes }: { notes: string[] }) {
  if (notes.length === 0) return null;
  return (
    <ul className="flex flex-wrap gap-1.5" data-testid="listing-flags">
      {notes.map((note) => (
        <li
          key={note}
          className="rounded-md border bg-muted px-1.5 py-0.5 text-xs text-muted-foreground"
        >
          {note}
        </li>
      ))}
    </ul>
  );
}

/** "Posted … · Apply by …" with a calendar icon, or nothing. */
export function ListingDatesLine({ dates }: { dates: string | null }) {
  if (!dates) return null;
  return (
    <p className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
      <CalendarDays className="size-3.5 shrink-0" aria-hidden="true" />
      {dates}
    </p>
  );
}

/** A feed card's Listing: the feed adds when it was first scored for the Student. */
type CardListing = ListingOut & { first_scored_at?: string | null };

/**
 * spec-feed-ux: "New" (first collected, or first scored for the Student, since their last feed
 * visit), the age ("Posted 3 days ago", or "Seen …" without a posting date), and next to it
 * "Posted 30+ days ago, may be closed" ("Seen …" without a posting date) and "Closes in N
 * days". Days are calendar days in India. `now` is the page's clock (passed in, so rendering
 * stays pure).
 */
export function ListingAgeFlags({
  listing,
  now,
  newSince = null,
}: {
  listing: Pick<CardListing, "posted_at" | "first_seen_at" | "deadline" | "first_scored_at">;
  now: number;
  newSince?: string | null;
}) {
  const fresh = isNewSince(listing, newSince);
  const age = ageLabel(listing, now);
  const old = isOldPosting(listing, now);
  const closes = closesSoonLabel(listing.deadline, now);
  if (!fresh && !age && !closes) return null;
  return (
    <div className="flex flex-wrap items-center gap-1.5 text-xs" data-testid="listing-age">
      {fresh ? (
        <Badge variant="brand" data-testid="listing-new">
          <Sparkles aria-hidden="true" />
          New
        </Badge>
      ) : null}
      {age ? (
        <span
          className="text-muted-foreground"
          title={formatTimestampDate(listing.posted_at) ?? undefined}
          data-testid="listing-age-label"
        >
          {age}
        </span>
      ) : null}
      {old ? (
        <Badge variant="warning" title={OLD_POSTING_HINT} data-testid="listing-old">
          <Clock aria-hidden="true" />
          {oldPostingLabel(listing)}
          <span className="sr-only">. {OLD_POSTING_HINT}</span>
        </Badge>
      ) : null}
      {closes ? (
        <Badge variant="warning" data-testid="listing-closes-soon">
          <CalendarClock aria-hidden="true" />
          {closes}
        </Badge>
      ) : null}
    </div>
  );
}

/**
 * One Listing in the browse list or the feed. All scraped text is rendered as plain text.
 * `badge` (the Match Score with "Why this score", in the feed and search results) is shown
 * beside the title. "Save" (idempotent) turns into "Saved · Open" once the Listing is saved;
 * `applicationId` (from the page's batch saved-state lookup) shows it as saved from the start.
 * With `now` (the feed) the card also shows its age flags ({@link ListingAgeFlags}) and, as
 * its one date line, the age (the posting date in its tooltip) plus "Apply by" when there is a
 * deadline. `actions` (the feed's "Not interested") sit beside Save.
 */
export function ListingCard({
  listing,
  badge,
  applicationId = null,
  now,
  newSince = null,
  actions,
}: {
  listing: CardListing;
  badge?: ReactNode;
  applicationId?: string | null;
  now?: number;
  newSince?: string | null;
  actions?: ReactNode;
}) {
  // spec-fresher-polish: with the age shown, the posting date is not repeated.
  const dates = listingDates(now !== undefined ? { ...listing, posted_at: null } : listing);
  return (
    <article
      className="card-lift flex h-full flex-col gap-4 rounded-xl border bg-card p-5 text-card-foreground shadow-xs hover:border-primary/25 hover:shadow-md has-focus-visible:border-primary/25 has-focus-visible:shadow-md"
      data-testid={`listing-${listing.id}`}
    >
      <div className="flex flex-col gap-2">
        <div className="flex items-start justify-between gap-3">
          <h2 className="min-w-0 leading-snug font-semibold tracking-tight break-words">
            <Link
              className="rounded-sm outline-none hover:text-primary focus-visible:ring-3 focus-visible:ring-ring/40"
              href={listingPath(listing.id)}
            >
              {listing.title}
            </Link>
          </h2>
          {badge}
        </div>
        <ListingMetaLine listing={listing} />
        <LevelBadges listing={listing} />
        <SalaryLine salary={salaryText(listing)} />
        <FlagNotes notes={flagNotes(listing)} />
        {now !== undefined ? <ListingAgeFlags listing={listing} now={now} newSince={newSince} /> : null}
        <ListingDatesLine dates={dates} />
      </div>
      <SkillChips skills={listing.skills} />
      <div className="mt-auto flex flex-wrap items-end justify-between gap-3 border-t pt-4">
        <ListingAttribution listing={listing} />
        <div className="flex flex-wrap items-start gap-2">
          {actions}
          <SaveListingButton
            key={applicationId ?? "unsaved"}
            listingId={listing.id}
            applicationId={applicationId}
          />
          <ApplyLink listing={listing} />
        </div>
      </div>
    </article>
  );
}
