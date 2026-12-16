// The stored job description on the listing page (spec-feed-ux). The API sends untrusted plain
// text: paragraphs split by a blank line, "• " lines are list items. These pure helpers turn
// it into blocks the page renders as React text nodes (never HTML), and find the Student's
// matched skills in it for highlighting.

// Relative imports: node --test erases type-only imports and cannot resolve the "@/" alias.
import type { ListingDetail } from "../api/types.gen.ts";
import { sourceKind } from "./listings.ts";

export type DescriptionBlock =
  | { kind: "heading"; text: string }
  | { kind: "paragraph"; lines: string[] }
  | { kind: "list"; items: string[] };

const BULLET = /^[•\-*·▪●◦‣∙]\s+/;
const HEADING_MAX_CHARS = 70;

function isBullet(line: string): boolean {
  return BULLET.test(line);
}

/** A short line ending with ":" (or a bare one-line paragraph before a list) is a heading. */
function isHeading(line: string): boolean {
  return line.length <= HEADING_MAX_CHARS && /:\s*$/.test(line) && !isBullet(line);
}

/** The blocks of a stored description. Consecutive bullets (even across a blank line) form
 * one list; a heading line ("Requirements:") becomes its own block. */
export function descriptionBlocks(text: string | null | undefined): DescriptionBlock[] {
  if (!text) return [];
  const blocks: DescriptionBlock[] = [];
  let paragraph: string[] = [];
  const flush = () => {
    if (paragraph.length) blocks.push({ kind: "paragraph", lines: paragraph });
    paragraph = [];
  };
  for (const raw of text.replace(/\r\n?/g, "\n").split("\n")) {
    const line = raw.trim();
    if (!line) {
      flush();
      continue;
    }
    if (isBullet(line)) {
      flush();
      const item = line.replace(BULLET, "");
      const last = blocks[blocks.length - 1];
      if (last?.kind === "list") last.items.push(item);
      else blocks.push({ kind: "list", items: [item] });
      continue;
    }
    if (isHeading(line) && paragraph.length === 0) {
      blocks.push({ kind: "heading", text: line.replace(/:\s*$/, "") });
      continue;
    }
    paragraph.push(line);
  }
  flush();
  return blocks;
}

/** Characters above which the description starts collapsed behind "Show more". */
export const COLLAPSE_AFTER_CHARS = 700;

export function isLongDescription(text: string | null | undefined): boolean {
  return (text ?? "").length > COLLAPSE_AFTER_CHARS;
}

export type Segment = { text: string; match: boolean };

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** ``text`` split into segments, the whole-word, case-insensitive occurrences of any of
 * ``terms`` marked. Terms like "C++" or "Node.js" match too (a word boundary is "not a
 * letter or digit" on either side). Longer terms win over their prefixes. */
export function highlightSegments(text: string, terms: readonly string[]): Segment[] {
  const unique = [...new Set(terms.map((t) => t.trim()).filter((t) => t.length >= 2))].sort(
    (a, b) => b.length - a.length,
  );
  if (!text || unique.length === 0) return text ? [{ text, match: false }] : [];
  const pattern = new RegExp(
    `(?<![\\p{L}\\p{N}])(${unique.map(escapeRegExp).join("|")})(?![\\p{L}\\p{N}])`,
    "giu",
  );
  const segments: Segment[] = [];
  let last = 0;
  for (const found of text.matchAll(pattern)) {
    const at = found.index ?? 0;
    if (at > last) segments.push({ text: text.slice(last, at), match: false });
    segments.push({ text: found[0], match: true });
    last = at + found[0].length;
  }
  if (last < text.length) segments.push({ text: text.slice(last), match: false });
  return segments;
}

type Described = Pick<
  ListingDetail,
  "source" | "source_label" | "description_kind" | "description" | "url" | "attribution_url"
>;

/** Where the full description lives: "Remote OK" (the aggregator's page), "LinkedIn", or
 * "the company site" (a career board); null for a job the Student added. */
export function fullDescriptionSite(listing: Pick<Described, "source" | "source_label">): string | null {
  const kind = sourceKind(listing.source);
  if (kind === "manual") return null;
  if (kind === "ats") return "the company site";
  return listing.source_label;
}

/** The note under the description: why it may be partial. */
export function descriptionNote(listing: Pick<Described, "description_kind" | "source_label">): string | null {
  if (listing.description_kind === "excerpt") {
    return `An excerpt only: ${listing.source_label}'s terms do not allow copying the whole description.`;
  }
  if (listing.description_kind === "trimmed") {
    return "Shortened to the main parts (requirements first).";
  }
  return null;
}

/** The message when nothing is saved yet. */
export function missingDescriptionMessage(listing: Pick<Described, "source" | "source_label">): string {
  const site = fullDescriptionSite(listing);
  return site
    ? `Description not saved yet. Open it on ${site}.`
    : "No description saved for this job.";
}
