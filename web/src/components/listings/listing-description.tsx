"use client";

import { ChevronDown, ChevronUp, ExternalLink } from "lucide-react";
import { useId, useState } from "react";

import type { ListingDetail } from "@/api";
import { Button } from "@/components/ui/button";
import {
  type DescriptionBlock,
  descriptionBlocks,
  descriptionNote,
  fullDescriptionSite,
  highlightSegments,
  isLongDescription,
  missingDescriptionMessage,
} from "@/lib/listing-description";
import { outboundLinks } from "@/lib/listings";
import { cn } from "@/lib/utils";

/** Text with the Student's matched skills marked. Text nodes only: never HTML. */
function Highlighted({ text, skills }: { text: string; skills: readonly string[] }) {
  return (
    <>
      {highlightSegments(text, skills).map((segment, index) =>
        segment.match ? (
          <mark
            key={index}
            className="rounded-sm bg-primary/15 px-0.5 text-foreground"
            data-testid="description-skill"
          >
            {segment.text}
          </mark>
        ) : (
          <span key={index}>{segment.text}</span>
        ),
      )}
    </>
  );
}

function Block({ block, skills }: { block: DescriptionBlock; skills: readonly string[] }) {
  if (block.kind === "heading") {
    return <h3 className="pt-1 text-sm font-semibold">{block.text}</h3>;
  }
  if (block.kind === "list") {
    return (
      <ul className="flex list-disc flex-col gap-1 pl-5">
        {block.items.map((item, index) => (
          <li key={index}>
            <Highlighted text={item} skills={skills} />
          </li>
        ))}
      </ul>
    );
  }
  return (
    <p>
      {block.lines.map((line, index) => (
        <span key={index}>
          {index > 0 ? <br /> : null}
          <Highlighted text={line} skills={skills} />
        </span>
      ))}
    </p>
  );
}

type Described = Pick<
  ListingDetail,
  "source" | "source_label" | "description" | "description_kind" | "url" | "attribution_url"
>;

/** The full-description link: the aggregator's own page when it has one (followed, as its
 * terms require), else the Apply URL. */
function FullDescriptionLink({ listing }: { listing: Described }) {
  const site = fullDescriptionSite(listing);
  const links = outboundLinks(listing);
  const target = links.badge ?? links.apply;
  if (!site || !target) return null;
  return (
    <a
      href={target.href}
      target="_blank"
      rel={target.rel}
      className="inline-flex w-fit items-center gap-1 text-sm font-medium text-primary underline-offset-2 hover:underline"
      data-testid="full-description-link"
    >
      Full description on {site}
      <ExternalLink className="size-3.5" aria-hidden="true" />
    </a>
  );
}

/**
 * The job description stored at collection (spec-feed-ux): paragraphs, headings and bullet
 * lists rendered as text, the Student's matched skills highlighted, collapsed behind "Show
 * more" when long. Listings collected before it say the description is not saved yet.
 */
export function ListingDescription({
  listing,
  matchedSkills,
}: {
  listing: Described;
  matchedSkills: readonly string[];
}) {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  const text = listing.description ?? null;
  const long = isLongDescription(text);
  const note = descriptionNote(listing);

  return (
    <section className="flex flex-col gap-3" aria-labelledby={`${bodyId}-title`} data-testid="listing-description">
      <h2 id={`${bodyId}-title`} className="text-sm font-medium">
        {listing.description_kind === "excerpt" ? "Description (excerpt)" : "Description"}
      </h2>
      {text ? (
        <>
          <div
            id={bodyId}
            className={cn(
              "relative flex flex-col gap-3 text-sm leading-relaxed break-words",
              long && !open && "max-h-72 overflow-hidden",
            )}
            data-testid="listing-description-text"
          >
            {descriptionBlocks(text).map((block, index) => (
              <Block key={index} block={block} skills={matchedSkills} />
            ))}
            {long && !open ? (
              <div
                className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-card to-transparent"
                aria-hidden="true"
              />
            ) : null}
          </div>
          {long ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-fit"
              aria-expanded={open}
              aria-controls={bodyId}
              onClick={() => setOpen((value) => !value)}
              data-testid="description-toggle"
            >
              {open ? "Show less" : "Show more"}
              {open ? <ChevronUp aria-hidden="true" /> : <ChevronDown aria-hidden="true" />}
            </Button>
          ) : null}
          {note ? (
            <p className="text-xs text-muted-foreground" data-testid="listing-description-note">
              {note}
            </p>
          ) : null}
        </>
      ) : (
        <p className="text-sm text-muted-foreground" data-testid="listing-description-missing">
          {missingDescriptionMessage(listing)}
        </p>
      )}
      <FullDescriptionLink listing={listing} />
    </section>
  );
}
