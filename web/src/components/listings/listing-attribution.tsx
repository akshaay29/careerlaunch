import { ExternalLink } from "lucide-react";

import type { ListingOut } from "@/api";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  NOT_AFFILIATED_NOTICE,
  applyLabel,
  attributionHref,
  outboundRel,
  safeExternalUrl,
  sourceLine,
} from "@/lib/listings";

/**
 * "via LinkedIn" (or "via Greenhouse · Stripe careers" for a company career board) plus the
 * not-affiliated notice. Shown on every card and detail page; a manual Listing (one the
 * Student added) says "Added by you" instead. An aggregator's line ("via Remote OK") is a
 * followed link back to the job on its site, as its terms require.
 */
type AttributedListing = Pick<ListingOut, "source" | "source_label"> &
  Partial<Pick<ListingOut, "company" | "url">>;

/** The Source line alone ("via Himalayas", "via Lever · Acme careers"): a followed link back
 * for an aggregator, plain text otherwise. */
export function SourceBadge({
  listing,
  className,
  testId = "listing-source",
}: {
  listing: AttributedListing;
  className?: string;
  testId?: string;
}) {
  const href = attributionHref({ source: listing.source, url: listing.url ?? null });
  if (!href) {
    return (
      <span className={cn("font-medium", className)} data-testid={testId}>
        {sourceLine(listing)}
      </span>
    );
  }
  return (
    <a
      href={href}
      target="_blank"
      rel={outboundRel(listing)}
      className={cn("w-fit font-medium underline-offset-2 hover:underline", className)}
      data-testid={testId}
    >
      {sourceLine(listing)}
    </a>
  );
}

export function ListingAttribution({ listing }: { listing: AttributedListing }) {
  return (
    <div className="flex flex-col gap-0.5 text-xs text-muted-foreground" data-testid="listing-attribution">
      <SourceBadge listing={listing} />
      <span>{NOT_AFFILIATED_NOTICE}</span>
    </div>
  );
}

/**
 * "Apply" opens the Listing's source page in a new tab. Rendered only for an http(s) URL (a
 * job added without a link has none);
 * `noopener noreferrer nofollow` so the job board gets no handle on this page or referrer,
 * except an aggregator's (Remote OK, Himalayas, Jobicy): their terms ask for a followed link,
 * so only `noopener` (see `outboundRel`).
 */
export function ApplyLink({
  listing,
}: {
  listing: Pick<ListingOut, "url" | "source" | "source_label">;
}) {
  const href = safeExternalUrl(listing.url);
  if (!href) return null;
  return (
    <Button asChild size="sm">
      <a href={href} target="_blank" rel={outboundRel(listing)} data-testid="listing-apply">
        {applyLabel(listing)}
        <ExternalLink aria-hidden="true" />
      </a>
    </Button>
  );
}
