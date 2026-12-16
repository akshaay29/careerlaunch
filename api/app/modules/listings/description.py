"""The bounded description a pool Listing keeps (spec-feed-ux, amends AD-7).

:func:`bound_description` turns a draft's plain-text description (the adapters'
``html_to_text`` output) into what is stored in ``listings.description``:

* **normalised:** invisible characters out, bullets as ``• `` lines, Markdown emphasis and
  ``#`` dropped from headings, one blank line between blocks;
* **split into sections** at real headings only: a known section name ("Requirements",
  "Responsibilities", "Benefits" …) or a short line ending with ``:`` and nothing after it.
  A "Label: value" line (``Skills: Python, Java``) is content, not a heading;
* **bounded:** at most :data:`DESCRIPTION_MAX_CHARS`. When the text is longer, the
  requirements section(s) (body of at least :data:`MIN_SECTION_BODY_CHARS`) are kept first,
  then the rest of the budget is filled with the other sections in their original order; the
  result keeps the original order and is never a bare heading.

Only a Source in :data:`FULL_TEXT_SOURCES` (the public ATS job-board APIs and the remote-job
aggregators, whose terms allow showing their jobs) keeps the full text. Every other Source
(LinkedIn: scraped, its terms forbid copying its content) keeps an excerpt of at most
:data:`EXCERPT_MAX_CHARS`: the requirements when they fit, else the start of the text.
Pure and deterministic: no I/O.

Storage arithmetic (prod, 2026-12-16): see the spec; 2,500 characters is about 1.4 KB after
``pglz`` TOAST compression.
"""

import re
from dataclasses import dataclass
from typing import Literal

DESCRIPTION_MAX_CHARS = 2_500
EXCERPT_MAX_CHARS = 500
# A requirements section with less body than this is a stray line, not the section.
MIN_SECTION_BODY_CHARS = 150
# The smallest useful piece when the budget forces a cut.
MIN_PIECE_CHARS = 200
# Sources whose terms allow showing the full description (ATS job-board APIs and the
# remote-job aggregators, spec-multi-source-collection). Everything else gets an excerpt.
FULL_TEXT_SOURCES = frozenset(
    {
        "greenhouse", "lever", "ashby", "smartrecruiters", "workable",
        "remoteok", "himalayas", "jobicy",
    }
)
# A Student's own job keeps its ``private_description`` instead; never this column.
NO_DESCRIPTION_SOURCES = frozenset({"manual"})

DescriptionKind = Literal["full", "trimmed", "excerpt"]
ELLIPSIS = "…"
_SEPARATOR = "\n\n"

# Zero-width space, word joiner, BOM and soft hyphen; ZWJ / ZWNJ stay (Indic scripts).
_INVISIBLE = re.compile("[​⁠﻿­]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_SPACE = re.compile("[ \t\r\f\v ]+")
# spec-fresher-polish: Lever's ". " and a nested list's "o " are bullets too.
_MARKER = r"(?:[•\-*·▪●◦‣∙.]|o(?=\s)|\d{1,2}[.)])"
_BULLET = re.compile(rf"^{_MARKER}\s+(?:{_MARKER}\s+)?")
_BULLET_ONLY = re.compile(r"^[•\-*·▪●◦‣∙]$")
_EMPHASIS = re.compile(r"\*\*|__")
_HASHES = re.compile(r"^#{1,6}\s*")

_APOS = r"(?:'|’)"
# A heading that starts the part of a posting a Student reads to judge fit.
_REQUIREMENT_NAME = (
    r"(?:(?:basic|minimum|preferred|required|key|desired|essential|technical|core)\s+)?"
    r"(?:qualifications?|requirements?|skills?|experience|competenc(?:y|ies))"
    r"(?:\s+(?:required|needed|and\s+experience|&\s+experience|you\s+need|and\s+qualifications"
    r"|&\s+qualifications))?"
    r"|eligibility(?:\s+criteria)?"
    rf"|what\s+(?:you{_APOS}ll|you\s+will|you)\s+(?:need|bring|have)"
    rf"|what\s+we{_APOS}re\s+looking\s+for|what\s+we\s+are\s+looking\s+for"
    rf"|what\s+we\s+(?:expect|need)|who\s+you\s+are|who\s+we{_APOS}re\s+looking\s+for"
    r"|you\s+(?:have|bring|should\s+have|will\s+need)|about\s+you"
    r"|must[\s-]+haves?|nice[\s-]+to[\s-]+haves?|good\s+to\s+have|bonus\s+points"
    r"|(?:desired|candidate|ideal\s+candidate)(?:\s+profile)?"
    r"|your\s+(?:profile|skills|background|qualifications)"
)
# Other section names a posting uses: they end a requirements section.
_OTHER_NAME = (
    r"about\s+(?:the\s+)?(?:role|job|team|us|company|position|opportunity)"
    r"|(?:key\s+)?responsibilities|(?:your\s+)?role|the\s+role|job\s+description|overview"
    rf"|what\s+you{_APOS}ll\s+do|what\s+you\s+will\s+do|what\s+you\s+do|in\s+this\s+role"
    r"|benefits|perks(?:\s+and\s+benefits)?|what\s+we\s+offer|why\s+join\s+us|why\s+us"
    r"|compensation|salary|pay\s+range|location|our\s+(?:team|mission|values|culture)"
    r"|equal\s+(?:employment\s+)?opportunity.*|eeo.*|how\s+to\s+apply|hiring\s+process"
    r"|the\s+team|team|mission|who\s+we\s+are|life\s+at\s+.*"
)
_HEADING_SUFFIX = r"\s*[:\-–—]?\s*$"
_REQUIREMENT_HEADING = re.compile(rf"^(?:the\s+)?(?:{_REQUIREMENT_NAME}){_HEADING_SUFFIX}", re.I)
_KNOWN_HEADING = re.compile(
    rf"^(?:the\s+)?(?:{_REQUIREMENT_NAME}|{_OTHER_NAME}){_HEADING_SUFFIX}", re.I
)
_HEADING_MAX_CHARS = 100


@dataclass(frozen=True)
class StoredDescription:
    text: str
    # True when the text is shorter than the source's (cut or an excerpt).
    trimmed: bool


def _clean_line(raw: str) -> str:
    line = _SPACE.sub(" ", raw).strip()
    if not line:
        return ""
    line = _BULLET.sub("• ", line)
    if not line.startswith("• "):
        line = _HASHES.sub("", line)
    return _EMPHASIS.sub("", line).strip()


def normalise(text: str) -> str:
    """Plain text with ``• `` bullets, trimmed lines and at most one blank line in a row; a
    blank line between two bullets is dropped (``</li><li>``)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL.sub("", _INVISIBLE.sub("", text))
    lines: list[str] = []
    pending_bullet = False
    for raw in text.split("\n"):
        line = _clean_line(raw)
        if _BULLET_ONLY.match(line):
            # A bullet glyph alone on its line (some HTML puts it in its own element).
            pending_bullet = True
            continue
        if line:
            if pending_bullet and not line.startswith("• "):
                line = f"• {line}"
            pending_bullet = False
        if not line and (not lines or not lines[-1]):
            continue
        lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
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


def is_heading(line: str) -> bool:
    """A real section heading: a known section name, or a short non-bullet line ending with
    ``:`` and nothing after it. "Skills: Python, Java" (content after the colon) is not."""
    if not line or line.startswith("• ") or len(line) > _HEADING_MAX_CHARS:
        return False
    if _KNOWN_HEADING.match(line):
        return True
    return line.endswith(":")


def is_requirement_heading(line: str) -> bool:
    return is_heading(line) and _REQUIREMENT_HEADING.match(line) is not None


@dataclass(frozen=True)
class Section:
    heading: str | None
    body: str

    @property
    def text(self) -> str:
        if self.heading is None:
            return self.body
        return f"{self.heading}\n{self.body}" if self.body else self.heading

    @property
    def requirements(self) -> bool:
        return (
            self.heading is not None
            and is_requirement_heading(self.heading)
            and len(self.body) >= MIN_SECTION_BODY_CHARS
        )


def sections(text: str) -> list[Section]:
    """Normalised ``text`` split at headings (blank lines inside a section are kept as one
    paragraph break; a heading's own following blank line is dropped)."""
    out: list[Section] = []
    heading: str | None = None
    body: list[str] = []

    def flush() -> None:
        content = "\n".join(body).strip("\n")
        if heading is not None or content:
            out.append(Section(heading, content))

    for line in text.split("\n"):
        if is_heading(line):
            flush()
            heading, body = line, []
            continue
        if not line and not body:
            continue  # the blank line html_to_text leaves after a heading
        body.append(line)
    flush()
    return out


def requirement_sections(text: str) -> str:
    """The requirements / qualifications section(s) of normalised ``text`` with a real body,
    joined; "" when none."""
    return _SEPARATOR.join(s.text for s in sections(text) if s.requirements)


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


def _has_body(text: str) -> bool:
    """Not just heading lines."""
    return any(line and not is_heading(line) for line in text.split("\n"))


def _fit(parts: list[Section], limit: int) -> str:
    """Requirements first, then the other sections in order, within ``limit``; the chosen
    pieces in their original order."""
    chosen: dict[int, str] = {}
    remaining = limit

    def take(index: int, section: Section) -> bool:
        nonlocal remaining
        cost = len(section.text) + (len(_SEPARATOR) if chosen else 0)
        if cost <= remaining:
            chosen[index] = section.text
            remaining -= cost
            return True
        room = remaining - (len(_SEPARATOR) if chosen else 0)
        if room >= MIN_PIECE_CHARS:
            piece = cut(section.text, room)
            if _has_body(piece):
                chosen[index] = piece
                remaining -= len(piece) + (len(_SEPARATOR) if len(chosen) > 1 else 0)
        return False

    order = [i for i, s in enumerate(parts) if s.requirements]
    order += [i for i, s in enumerate(parts) if not s.requirements]
    for index in order:
        if not take(index, parts[index]) and not parts[index].requirements:
            break  # the budget is spent: keep the order, add nothing after a cut
    return _SEPARATOR.join(chosen[i] for i in sorted(chosen))


def bound_description(source: str, text: str | None) -> StoredDescription | None:
    """What a Listing of ``source`` stores for the description ``text``; None for nothing
    to store (empty, or a manual Listing)."""
    if source in NO_DESCRIPTION_SOURCES or not text:
        return None
    clean = normalise(text)
    if not clean or not _has_body(clean):
        return None
    if source not in FULL_TEXT_SOURCES:
        requirements = requirement_sections(clean)
        if requirements and len(requirements) <= EXCERPT_MAX_CHARS:
            excerpt = requirements
        else:
            excerpt = cut(clean, EXCERPT_MAX_CHARS)
        return StoredDescription(excerpt, excerpt != clean)
    if len(clean) <= DESCRIPTION_MAX_CHARS:
        return StoredDescription(clean, False)
    bounded = _fit(sections(clean), DESCRIPTION_MAX_CHARS)
    if not bounded or not _has_body(bounded):
        bounded = cut(clean, DESCRIPTION_MAX_CHARS)
    return StoredDescription(bounded, True)


def kind_of(source: str, trimmed: bool | None) -> DescriptionKind:
    """How the stored text relates to the source's: ``excerpt`` (an excerpt Source),
    ``trimmed`` or ``full``."""
    if source not in FULL_TEXT_SOURCES:
        return "excerpt"
    return "trimmed" if trimmed else "full"
