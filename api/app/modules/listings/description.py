"""The bounded description a pool Listing keeps (spec-feed-ux, amends AD-7).

:func:`bound_description` turns a draft's plain-text description into what is stored in
``listings.description``: normalised (control characters out, bullets as ``• `` lines, one
blank line between paragraphs) and capped at :data:`DESCRIPTION_MAX_CHARS`. A Source in
:data:`EXCERPT_SOURCES` (LinkedIn: scraped, its terms forbid copying its content) keeps only a
short excerpt of :data:`EXCERPT_MAX_CHARS`. When the text is too long, the requirements /
qualifications section is kept in preference to the rest. Pure and deterministic: no I/O.

Storage arithmetic (prod, 2026-12-16): see the spec; 2,500 characters is about 1.4 KB after
``pglz`` TOAST compression.
"""

import re
from dataclasses import dataclass
from typing import Literal

DESCRIPTION_MAX_CHARS = 2_500
EXCERPT_MAX_CHARS = 500
# The lead (first paragraph) kept in front of the requirements section of a long text.
LEAD_MAX_CHARS = 400
EXCERPT_SOURCES = frozenset({"linkedin"})
# A Student's own job keeps its ``private_description`` instead; never this column.
NO_DESCRIPTION_SOURCES = frozenset({"manual"})

DescriptionKind = Literal["full", "trimmed", "excerpt"]
ELLIPSIS = "…"

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‍⁠﻿­]")
_SPACE = re.compile(r"[ \t\r\f\v ]+")
_BULLET = re.compile(r"^(?:[•\-*·▪●◦‣∙]|\d{1,2}[.)])\s+")
_BULLET_ONLY = re.compile(r"^[•\-*·▪●◦‣∙]$")

# A heading that starts the part of a posting a Student reads to judge fit.
_REQUIREMENT_HEADING = re.compile(
    r"^(?:the\s+)?(?:"
    r"(?:basic|minimum|preferred|required|key|desired|essential|technical|core)\s+"
    r"(?:qualifications?|requirements?|skills?|experience|competenc(?:y|ies))"
    r"|requirements?|qualifications?|eligibility(?:\s+criteria)?"
    r"|skills?(?:\s+(?:required|needed|and\s+experience|&\s+experience|you\s+need))?"
    r"|what\s+(?:you(?:'|’)ll|you\s+will|you)\s+(?:need|bring|have)"
    r"|what\s+we(?:'|’)re\s+looking\s+for|what\s+we\s+are\s+looking\s+for"
    r"|what\s+we\s+(?:expect|need)|who\s+you\s+are|who\s+we(?:'|’)re\s+looking\s+for"
    r"|you\s+(?:have|bring|should\s+have|will\s+need)|about\s+you"
    r"|must[\s-]+haves?|nice[\s-]+to[\s-]+haves?|good\s+to\s+have"
    r"|(?:desired|candidate|ideal\s+candidate)(?:\s+profile)?|experience\s+required"
    r"|your\s+(?:profile|skills|background|qualifications)"
    r")\b[^.!?]{0,40}:?$",
    re.I,
)
# Any short line that looks like a heading (ends a requirements section).
_HEADING_MAX_CHARS = 70


@dataclass(frozen=True)
class StoredDescription:
    text: str
    # True when the text is shorter than the source's (cut or an excerpt).
    trimmed: bool


def normalise(text: str) -> str:
    """Plain text with ``• `` bullets, trimmed lines and at most one blank line in a row."""
    text = _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    lines: list[str] = []
    pending_bullet = False
    for raw in text.split("\n"):
        line = _SPACE.sub(" ", raw).strip()
        if _BULLET_ONLY.match(line):
            # A bullet glyph alone on its line (some HTML puts it in its own element).
            pending_bullet = True
            continue
        if line:
            line = _BULLET.sub("• ", line)
            if pending_bullet and not line.startswith("• "):
                line = f"• {line}"
            pending_bullet = False
        if not line and (not lines or not lines[-1]):
            continue
        lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
    # A blank line between two bullets (``</li>`` then ``<li>``) is not a paragraph break.
    lines = [
        line
        for i, line in enumerate(lines)
        if line
        or not (
            0 < i < len(lines) - 1
            and lines[i - 1].startswith("• ")
            and lines[i + 1].startswith("• ")
        )
    ]
    return "\n".join(lines)


def _is_heading(line: str, *, after_blank: bool) -> bool:
    """A heading-like line: short, not a bullet, and ending with ``:``, or standing after a
    blank line with no closing punctuation (a bare "Benefits" line)."""
    if not line or line.startswith("• ") or len(line) > _HEADING_MAX_CHARS:
        return False
    return line.endswith(":") or (after_blank and not re.search(r"[.!?,;]$", line))


def _is_requirement_heading(line: str) -> bool:
    return (
        bool(line)
        and not line.startswith("• ")
        and len(line) <= _HEADING_MAX_CHARS
        and _REQUIREMENT_HEADING.match(line.strip(" *#:-–—")) is not None
    )


def requirement_sections(text: str) -> str:
    """The requirements / qualifications section(s) of normalised ``text``, each from its
    heading to the next heading-like line that is not itself a requirements heading; ""
    when none is found."""
    lines = text.split("\n")
    kept: list[str] = []
    inside = False
    for index, line in enumerate(lines):
        if _is_requirement_heading(line):
            inside = True
            if kept and kept[-1]:
                kept.append("")
            kept.append(line)
            continue
        after_blank = index == 0 or not lines[index - 1]
        if (
            inside
            and _is_heading(line, after_blank=after_blank)
            and index + 1 < len(lines)
            and lines[index + 1]
        ):
            # A new, non-requirements section starts (a heading followed by its body).
            inside = False
            continue
        if inside:
            kept.append(line)
    while kept and not kept[-1]:
        kept.pop()
    return "\n".join(kept)


def cut(text: str, limit: int) -> str:
    """``text`` at most ``limit`` characters long, ending at a line end, else a sentence end,
    else a word end in the second half, with ``…`` when anything was cut."""
    if len(text) <= limit:
        return text
    room = limit - len(ELLIPSIS)
    head = text[:room]
    floor = room // 2
    for marker in ("\n", ". ", "; ", " "):
        at = head.rfind(marker)
        if at >= floor:
            end = at + (1 if marker == ". " else 0)
            return head[:end].rstrip() + ELLIPSIS
    return head.rstrip() + ELLIPSIS


def _lead(text: str) -> str:
    first = text.split("\n\n", 1)[0]
    return cut(first, LEAD_MAX_CHARS)


def bound_description(source: str, text: str | None) -> StoredDescription | None:
    """What a Listing of ``source`` stores for the description ``text``; None for nothing
    to store (empty, or a manual Listing)."""
    if source in NO_DESCRIPTION_SOURCES or not text:
        return None
    clean = normalise(text)
    if not clean:
        return None
    if source in EXCERPT_SOURCES:
        section = requirement_sections(clean)
        chosen = section or clean
        excerpt = cut(chosen, EXCERPT_MAX_CHARS)
        return StoredDescription(excerpt, excerpt != clean)
    if len(clean) <= DESCRIPTION_MAX_CHARS:
        return StoredDescription(clean, False)
    section = requirement_sections(clean)
    if section:
        lead = _lead(clean)
        if section.startswith(lead) or lead in section:
            combined = section
        else:
            combined = f"{lead}\n\n{section}"
        return StoredDescription(cut(combined, DESCRIPTION_MAX_CHARS), True)
    return StoredDescription(cut(clean, DESCRIPTION_MAX_CHARS), True)


def kind_of(source: str, trimmed: bool | None) -> DescriptionKind:
    """How the stored text relates to the source's: ``excerpt`` (an excerpt Source),
    ``trimmed`` or ``full``."""
    if source in EXCERPT_SOURCES:
        return "excerpt"
    return "trimmed" if trimmed else "full"
