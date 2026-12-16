"use client";

import {
  Briefcase,
  Building2,
  CalendarClock,
  CalendarDays,
  FileQuestion,
  IndianRupee,
  MapPin,
  RefreshCw,
  type LucideIcon,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";

import {
  type ListingMatch,
  type ListingDetail as ListingDetailData,
  getApplicationForListing,
  getListing,
  getListingMatch,
} from "@/api";
import { LogInAgainLink } from "@/components/auth/log-in-again-link";
import { MatchScoreBadge } from "@/components/matching/score-breakdown-view";
import { SaveListingButton } from "@/components/tracker/save-listing-button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { EmptyState } from "@/components/ui/empty-state";
import { SkeletonList } from "@/components/ui/skeleton";
import {
  MANUAL_SOURCE,
  formatDate,
  formatJobType,
  formatTimestampDate,
  flagNotes,
  salaryText,
} from "@/lib/listings";

import { DeleteManualListing } from "./delete-manual-listing";
import { NotInterestedButton } from "./not-interested-button";
import { ApplyLink, ListingAttribution } from "./listing-attribution";
import { ListingDescription } from "./listing-description";
import { FlagNotes, LevelBadges, ListingAgeFlags, SkillChips } from "./listing-card";

type Load =
  | { kind: "loading" }
  | { kind: "ok"; listing: ListingDetailData }
  | { kind: "not-found" }
  | { kind: "signed-out" }
  | { kind: "error"; message: string };

async function fetchListing(id: string): Promise<Load> {
  try {
    const { data, response } = await getListing({ path: { listing_id: id } });
    if (data) return { kind: "ok", listing: data };
    if (response?.status === 401) return { kind: "signed-out" };
    // 404 (not visible, expired or unknown) and 422 (not a valid id) look the same.
    if (response?.status === 404 || response?.status === 422) return { kind: "not-found" };
    return { kind: "error", message: `HTTP ${response?.status ?? "?"}` };
  } catch {
    return { kind: "error", message: "API unreachable" };
  }
}

/** The Student's Match Score of this Listing, or null when it cannot be had (no badge then). */
async function fetchScore(id: string): Promise<ListingMatch | null> {
  try {
    const { data } = await getListingMatch({ path: { listing_id: id } });
    return data ?? null;
  } catch {
    return null;
  }
}

/** My Application for this Listing: its id, null when not saved, or undefined when the
 * lookup failed (the Save button then simply shows "Save"; saving is idempotent). */
async function fetchSaved(id: string): Promise<string | null | undefined> {
  try {
    const { data } = await getApplicationForListing({ path: { listing_id: id } });
    return data ? data.application_id : undefined;
  } catch {
    return undefined;
  }
}

/** Saved state: still being looked up, the Application id (null when not saved), or
 * unknown (the lookup failed: Save still works, and a delete is worded for a tracked job). */
type Saved =
  | { kind: "loading" }
  | { kind: "done"; applicationId: string | null }
  | { kind: "unknown" };

/**
 * Loads the Listing, then, only when it loaded, its Match Score and my saved state by the
 * server's id (so neither depends on the URL's spelling of the id), each applied as it
 * arrives. The score is optional: when it fails the page renders without a badge.
 */
async function loadListing(
  id: string,
  request: { current: number },
  setLoad: (load: Load) => void,
  setMatch: (match: ListingMatch | null) => void,
  setSaved: (saved: Saved) => void,
) {
  const mine = ++request.current;
  setSaved({ kind: "loading" });
  const next = await fetchListing(id);
  if (request.current !== mine) return;
  setLoad(next);
  if (next.kind !== "ok") return;
  // Independent: the badge never waits on the saved lookup, nor the Save button on the score.
  void fetchScore(next.listing.id).then((found) => {
    if (request.current === mine && found) setMatch(found);
  });
  void fetchSaved(next.listing.id).then((saved) => {
    if (request.current !== mine) return;
    setSaved(saved === undefined ? { kind: "unknown" } : { kind: "done", applicationId: saved });
  });
}

function Fact({
  label,
  value,
  icon: Icon,
}: {
  label: string;
  value: string | null;
  icon: LucideIcon;
}) {
  if (!value) return null;
  return (
    <div className="flex items-start gap-3 text-sm">
      <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
        <Icon className="size-4" aria-hidden="true" />
      </span>
      <div className="flex min-w-0 flex-col">
        <dt className="text-xs text-muted-foreground">{label}</dt>
        <dd className="font-medium break-words">{value}</dd>
      </div>
    </div>
  );
}

/** One Listing by id. All scraped text is rendered as plain text. Used by /listings/[id]. */
export function ListingDetail({ id }: { id: string }) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [match, setMatch] = useState<ListingMatch | null>(null);
  const [saved, setSaved] = useState<Saved>({ kind: "loading" });
  // The page's clock for the age flags (read once, so rendering stays pure).
  const [now] = useState(() => Date.now());
  // Bumped by each load (mount, id change, Try again) and on unmount: only the latest load
  // may set state.
  const request = useRef(0);

  useEffect(() => {
    void loadListing(id, request, setLoad, setMatch, setSaved);
    const current = request;
    return () => {
      current.current += 1;
    };
  }, [id]);

  if (load.kind === "loading") {
    return <SkeletonList label="Loading Listing…" count={1} />;
  }
  if (load.kind === "signed-out") {
    return (
      <Alert variant="warning">
        <AlertDescription className="text-foreground">
          <p>
            Your session has ended.{" "}
            <LogInAgainLink />
          </p>
        </AlertDescription>
      </Alert>
    );
  }
  if (load.kind === "not-found") {
    return (
      <EmptyState
        icon={FileQuestion}
        data-testid="listing-not-found"
        description="This Listing is not available. It may have expired."
      />
    );
  }
  if (load.kind === "error") {
    return (
      <Alert variant="destructive">
        <AlertDescription className="flex flex-col items-start gap-3">
          <p role="alert" className="text-destructive">
            Could not load this Listing ({load.message}).
          </p>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => {
              setLoad({ kind: "loading" });
              void loadListing(id, request, setLoad, setMatch, setSaved);
            }}
          >
            <RefreshCw aria-hidden="true" />
            Try again
          </Button>
        </AlertDescription>
      </Alert>
    );
  }

  const { listing } = load;
  return (
    <article
      className="flex flex-col gap-6 rounded-xl border bg-card p-5 text-card-foreground shadow-xs sm:p-8"
      data-testid="listing-detail"
    >
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 flex-col gap-1.5">
          <h1 className="text-2xl font-semibold tracking-tight break-words sm:text-3xl">
            {listing.title}
          </h1>
          {listing.company ? (
            <p className="inline-flex items-center gap-1.5 text-muted-foreground break-words">
              <Building2 className="size-4 shrink-0" aria-hidden="true" />
              {listing.company}
            </p>
          ) : null}
          <LevelBadges listing={listing} />
          {/* spec-fresher-polish: the age and "may be closed" flag, as on the feed's cards. */}
          <ListingAgeFlags listing={listing} now={now} />
        </div>
        {match && match.listing_id === listing.id ? (
          <MatchScoreBadge listingId={listing.id} score={match.score} initial={match} />
        ) : null}
      </div>
      <dl className="grid grid-cols-1 gap-4 border-y py-5 sm:grid-cols-2">
        <Fact label="Location" icon={MapPin} value={listing.location || null} />
        <Fact label="Job type" icon={Briefcase} value={formatJobType(listing.job_type)} />
        <Fact label="Posted" icon={CalendarDays} value={formatTimestampDate(listing.posted_at)} />
        <Fact label="Apply by" icon={CalendarClock} value={formatDate(listing.deadline)} />
        <Fact label="Pay" icon={IndianRupee} value={salaryText(listing)} />
      </dl>
      <FlagNotes notes={flagNotes(listing)} />
      {listing.skills.length > 0 ? (
        <section className="flex flex-col gap-2">
          <h2 className="text-sm font-medium">Skills</h2>
          <SkillChips skills={listing.skills} />
        </section>
      ) : null}
      {listing.source !== MANUAL_SOURCE ? (
        <ListingDescription
          listing={listing}
          matchedSkills={
            match && match.listing_id === listing.id
              ? match.breakdown.matched_skills.map((skill) => skill.label)
              : []
          }
        />
      ) : null}
      <div className="flex flex-wrap items-start gap-2 border-t pt-5">
        {saved.kind !== "loading" ? (
          <SaveListingButton
            key={saved.kind === "done" ? (saved.applicationId ?? "unsaved") : "unknown"}
            listingId={listing.id}
            applicationId={saved.kind === "done" ? saved.applicationId : null}
            onChange={(applicationId) => setSaved({ kind: "done", applicationId })}
          />
        ) : null}
        <ApplyLink listing={listing} />
        {listing.source !== MANUAL_SOURCE ? <NotInterestedButton listingId={listing.id} /> : null}
        {listing.source === MANUAL_SOURCE && saved.kind !== "loading" ? (
          // A job the Student added (only they can open it): it can be deleted. Tracked or
          // not decides the wording; unknown (null) gets the cautious one.
          <DeleteManualListing
            listingId={listing.id}
            tracked={saved.kind === "done" ? saved.applicationId !== null : null}
          />
        ) : null}
      </div>
      <ListingAttribution listing={listing} />
    </article>
  );
}
