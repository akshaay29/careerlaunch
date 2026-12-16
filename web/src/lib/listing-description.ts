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

// spec-fresher-polish: Lever's ". " and a nested list's "o " are bullets too (text stored
// before the API cleaned them).
const BULLET = /^(?:[•\-*·▪●◦‣∙.]|o)\s+/;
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

/** Skill labels that are also everyday words or letters: matched only as written ("Go", not
 * "go"; "Express", not "express"). Every label of 1-2 characters is treated the same way. */
const CASE_SENSITIVE_TERMS = new Set(["go", "r", "c", "excel", "express"]);
/** The only 1-character skills worth highlighting (as written, whole tokens). */
const ONE_CHAR_TERMS = new Set(["C", "R"]);
/** URL-like tokens (links, domains, emails): never highlighted inside. */
const URL_LIKE = /(?:https?:\/\/|www\.)\S+|\S+@\S+\.\S+|\b[\w-]+(?:\.[\w-]+)+\/\S*/giu;

function termPattern(terms: string[], flags: string): RegExp | null {
  if (terms.length === 0) return null;
  // A term ending in a symbol ("C++", "C#") may be followed by a version digit ("C++17"); one
  // ending in a letter is not the start of "C++" / "C#".
  const alternatives = terms.map((t) =>
    /[\p{L}\p{N}]$/u.test(t)
      ? `${escapeRegExp(t)}(?![\\p{L}\\p{N}+#])`
      : `${escapeRegExp(t)}(?![\\p{L}])`,
  );
  return new RegExp(`(?<![\\p{L}\\p{N}])(?:${alternatives.join("|")})`, flags);
}

type Hit = { at: number; end: number };

function hits(text: string, offset: number, patterns: RegExp[]): Hit[] {
  const found: Hit[] = [];
  for (const pattern of patterns) {
    for (const m of text.matchAll(pattern)) {
      const at = offset + (m.index ?? 0);
      found.push({ at, end: at + m[0].length });
    }
  }
  return found;
}

/** ``text`` split into segments, the whole-word occurrences of any of ``terms`` marked:
 * case-insensitive, except short or ambiguous labels (1-2 characters, "Go", "Excel",
 * "Express"), which match only as written. "C" and "R" are the only 1-character terms. Terms
 * like "C++" or "Node.js" match too (a word boundary is "not a letter or digit" on either
 * side; "C++17" counts). Nothing inside a URL-like token is marked. Longer terms win over
 * their prefixes. */
export function highlightSegments(text: string, terms: readonly string[]): Segment[] {
  const unique = [...new Set(terms.map((t) => t.trim()))]
    .filter((t) => t.length >= 2 || ONE_CHAR_TERMS.has(t))
    .sort((a, b) => b.length - a.length);
  if (!text || unique.length === 0) return text ? [{ text, match: false }] : [];
  const exact = (t: string) => t.length <= 2 || CASE_SENSITIVE_TERMS.has(t.toLowerCase());
  const patterns = [
    termPattern(unique.filter((t) => !exact(t)), "giu"),
    termPattern(unique.filter(exact), "gu"),
  ].filter((p): p is RegExp => p !== null);

  // Search only between URL-like tokens.
  const found: Hit[] = [];
  let from = 0;
  for (const url of text.matchAll(URL_LIKE)) {
    const at = url.index ?? 0;
    found.push(...hits(text.slice(from, at), from, patterns));
    from = at + url[0].length;
  }
  found.push(...hits(text.slice(from), from, patterns));

  // Earliest first, the longer one at the same place; overlaps dropped.
  found.sort((a, b) => a.at - b.at || b.end - a.end);
  const segments: Segment[] = [];
  let last = 0;
  for (const hit of found) {
    if (hit.at < last) continue;
    if (hit.at > last) segments.push({ text: text.slice(last, hit.at), match: false });
    segments.push({ text: text.slice(hit.at, hit.end), match: true });
    last = hit.end;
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
