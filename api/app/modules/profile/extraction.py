"""profile.extraction: parse a Resume in a sandboxed child, then interpret its text (FR-4).

Parse in the child, interpret in the parent:

* :func:`run_parser` runs ``extract_worker.py`` in a separate Python process (isolated mode,
  no shell) with the bytes on stdin, a wall-time limit (the child is killed on timeout), an
  address-space limit applied by the child, a page cap and a character cap. Any crash,
  timeout, limit or non-zero exit raises :class:`ParserFailed`. The API process never imports
  pdfplumber or python-docx.
* :func:`interpret` is pure: canonical skills via ``core.skills.normalize`` and Education /
  Experience entries split by section headings.

No LLM and no network call happens here. The text itself is never stored or logged.
"""

import asyncio
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from app.core import skills
from app.modules.profile.files import DOCX, PDF

WORKER_PATH = Path(__file__).with_name("extract_worker.py")

# Must fit the after-response priority drain's work budget (core.jobs
# PRIORITY_DRAIN_TIMEOUT_SECONDS 30 - core.jobs WORKER_SHUTDOWN_GRACE_SECONDS 5 = 25 s), so the
# parser's own timeout fires (-> ``failed``) before the drain cancels the job.
TIMEOUT_SECONDS = 20.0
MAX_MEMORY_BYTES = 256 * 1024 * 1024
MAX_TEXT_CHARS = 200_000
MAX_PAGES = 50
# Fewer non-whitespace characters than this means no usable text (e.g. a scanned PDF).
MIN_READABLE_CHARS = 50
MAX_SECTION_ENTRIES = 20
MAX_ENTRY_CHARS = 300

_KINDS = {PDF: "pdf", DOCX: "docx"}

Section = Literal["education", "experience"]
# Headings that start a captured section (compared case-insensitively, trailing ":" ignored).
SECTION_HEADINGS: dict[str, Section] = {
    "education": "education",
    "experience": "experience",
    "work experience": "experience",
    "internships": "experience",
    "projects": "experience",
    "professional experience": "experience",
    "work history": "experience",
    "employment": "experience",
    "employment history": "experience",
    "internship": "experience",
    "academic projects": "experience",
    "personal projects": "experience",
    "academic background": "education",
    "education & qualifications": "education",
    "education and qualifications": "education",
}
# Other common headings: they end the current section without starting a captured one.
OTHER_HEADINGS = frozenset(
    {
        "skills",
        "technical skills",
        "key skills",
        "core skills",
        "skills and interests",
        "summary",
        "profile",
        "professional summary",
        "objective",
        "career objective",
        "certifications",
        "certificates",
        "courses",
        "coursework",
        "relevant coursework",
        "achievements",
        "awards",
        "honors",
        "honours",
        "awards and achievements",
        "publications",
        "interests",
        "hobbies",
        "languages",
        "contact",
        "references",
        "activities",
        "extracurricular activities",
        "extra-curricular activities",
        "positions of responsibility",
        "volunteering",
        "volunteer experience",
        "leadership",
    }
)
_BULLETS = ("•", "·", "▪", "◦", "●", "-", "*", "–", "—", "»", "")
_WS = re.compile(r"\s+")

# --- Text clean-up (spec-feed-quality): pdfminer artefacts shown to the Student.
# A glyph pdfminer could not map, printed as "(cid:136)": at a line start it is almost always
# a bullet; anywhere else it is dropped.
_CID_AT_START = re.compile(r"^([ \t]*)(?:\(cid:\d+\)[ \t]*)+", re.MULTILINE)
_CID = re.compile(r"\(cid:\d+\)")
# A glyph code touching a letter: most often a ligature pdfminer could not map
# ("Pro(cid:976)ciency", "e(cid:30)cient"). The letters around it are kept.
_CID_IN_WORD = re.compile(r"([^\W\d_]*)\(cid:(\d+)\)([^\W\d_]*)")
# The ligatures a code may stand for, longest first, and the codes of the classic TeX fonts.
_LIGATURES = ("ffi", "ffl", "ff", "fi", "fl")
_CID_LIGATURES = {"11": "ff", "12": "fi", "13": "fl", "14": "ffi", "15": "ffl"}
# Resume words with a ligature: a code is read as the ligature that spells one of these.
_LIGATURE_WORDS = frozenset(
    """
    proficiency proficient efficient efficiency efficiently inefficient sufficient
    certified certificate certificates certification certifications certify specific
    specifically specification specifications classification profile profiles profiling
    field fields final finance financial find finding findings first fix fixed fixes
    fixing firm firmware firebase firewall fintech configuration configure configured
    identified identify identification notification notifications verified verification
    modified modification simplified unified scientific significant significantly
    benefit benefits office officer official offline offer offered offering offers effort
    efforts effect effects effective effectively affect affected affiliate affiliated
    difficult difficulty traffic staff staffing different difference differential
    workflow workflows flow flows flask flutter fluent fluency flexible flexibility
    reflect reflected influence influenced inflation conflict conflicts flight float
    floating platform platforms flagship flag flags overflow overflowing
    """.split()
)
# Words that start in lower case but begin a new line, never the rest of the one before.
_CAMEL_START = re.compile(r"^(?:[a-z]+[A-Z]\w*|npm|pnpm|macos|ios)\b")
# A heading line: "Software Engineer, Acme" or "Intern – Acme Corp".
_HEADING_LIKE = re.compile(r"^[A-Z][^,–—]{0,60}(?:,|\s[-–—]\s)\s*[A-Z]")
# Zero-width characters, the soft hyphen and the byte-order mark: invisible, never meant.
_INVISIBLE = re.compile("[­​‌‍⁠﻿]")
# Horizontal whitespace other than the plain space (NBSP, thin and em spaces, tabs...).
_ODD_SPACE = re.compile(r"[^\S\n]+")
# "DSA,DBMS,OS": a comma glued between two letters gets a space, so the line can wrap.
_GLUED_COMMA = re.compile(r"(?<=[^\W\d_]),(?=[^\W\d_])")
# A line ending like this continues on the next one (pdfminer split it mid-sentence).
# Conservative: no "+", "a", "an" or "as" ("C++", "Grade A", "such as" end lines on purpose).
_JOINS_NEXT = re.compile(
    r"(?:[,&/(\-–]|\b(?:and|or|of|to|in|for|with|the|at|on|by|from|using|via|"
    r"including)\b)$",
    re.IGNORECASE,
)
_STARTS_LOWER = re.compile(r"^[a-z(]")
# "high-" then "performance": a word broken at its hyphen.
_HYPHEN_BREAK = re.compile(r"[^\W\d_]-$")


def _ligature(match: re.Match[str]) -> str:
    before, code, after = match.group(1), match.group(2), match.group(3)
    if not before and not after:
        return match.group(0)  # between non-letters: dropped by _CID below
    for ligature in _LIGATURES:
        if f"{before}{ligature}{after}".casefold() in _LIGATURE_WORDS:
            return f"{before}{ligature}{after}"
    # The classic codes only inside a word ("Django(cid:12)" is not "Djangofi").
    if before and after and code in _CID_LIGATURES:
        return f"{before}{_CID_LIGATURES[code]}{after}"
    return f"{before}{after}"


def clean_text(text: str) -> str:
    """The parsed text without pdfminer artefacts: ``(cid:N)`` glyph codes (a bullet at a
    line start; inside a word the ligature it most likely stands for, else nothing, the
    letters kept; dropped between non-letters), invisible characters, odd whitespace
    (collapsed to one space per run; line breaks kept) and commas glued between words
    ("A,B" -> "A, B")."""
    text = _CID_AT_START.sub(r"\1• ", text)
    text = _CID_IN_WORD.sub(_ligature, text)
    text = _CID.sub("", text)
    text = _INVISIBLE.sub("", text)
    text = _ODD_SPACE.sub(" ", text)
    return _GLUED_COMMA.sub(", ", text)


def _continues(previous: str, line: str) -> bool:
    """Whether ``line`` (not a bullet) is the rest of ``previous``, split mid-sentence: it
    starts in lower case (not a brand such as "iOS" or "npm"), or ``previous`` ends with a
    joiner and ``line`` does not look like a heading ("Engineer, Acme")."""
    if _CAMEL_START.match(line):
        return False
    if _STARTS_LOWER.match(line):
        return True
    return bool(_JOINS_NEXT.search(previous.rstrip())) and not _HEADING_LIKE.match(line)


def _joined(previous: str, line: str) -> str:
    """``previous`` and its continuation ``line``: "high-" + "performance" without a space."""
    if _HYPHEN_BREAK.search(previous) and line[:1].islower():
        return f"{previous}{line}"
    return f"{previous} {line}"


def tidy_entries(entries: list[str]) -> list[str]:
    """Stored or fresh section entries, cleaned (:func:`clean_text`, whitespace collapsed per
    line) and re-joined: an entry that starts mid-sentence (lower case, or the entry before
    ends with a joiner such as "," or "and") is the rest of the one before it. At most
    ``MAX_SECTION_ENTRIES`` entries of ``MAX_ENTRY_CHARS`` characters. Used at extraction and
    when a stored Skill Profile is read (entries stored before this clean-up)."""
    out: list[str] = []
    for raw in entries:
        if not isinstance(raw, str):
            continue
        lines = [_WS.sub(" ", line).strip() for line in clean_text(raw).splitlines()]
        lines = [line for line in lines if line]
        if not lines:
            continue
        text = "\n".join(lines)
        if out and not _is_bullet(lines[0]) and _continues(out[-1].splitlines()[-1], lines[0]):
            out[-1] = _joined(out[-1], text)
        else:
            out.append(text)
    return [bounded_entry(entry) for entry in out[:MAX_SECTION_ENTRIES]]


ELLIPSIS = "…"
# A cut looks this far back for a word boundary before cutting inside a word.
_CUT_LOOKBACK = 60
_SENTENCE_END = (".", "!", "?", ")", ELLIPSIS)


def bounded_entry(entry: str) -> str:
    """At most ``MAX_ENTRY_CHARS`` characters, cut at a word boundary with "…"
    (spec-fresher-polish: never "Developed a Re"). An entry stored by an older release was cut
    at exactly ``MAX_ENTRY_CHARS``, maybe mid-word: one of that length that does not end a
    sentence is re-cut the same way. Idempotent."""
    text = entry.rstrip()
    if len(text) < MAX_ENTRY_CHARS or (
        len(text) == MAX_ENTRY_CHARS and text.endswith(_SENTENCE_END)
    ):
        return text
    head = text[: MAX_ENTRY_CHARS - 1]
    space = max(head.rfind(" "), head.rfind("\n"))
    if space >= len(head) - _CUT_LOOKBACK:
        head = head[:space]
    return head.rstrip(" ,;:-–—\n") + ELLIPSIS


class ParserFailed(Exception):
    """The child crashed, timed out, hit a limit or returned bad output. The message is a
    short reason code only (never document content)."""


@dataclass(frozen=True)
class ExtractionResult:
    status: Literal["ready", "unreadable", "failed"]
    skills: list[str] = field(default_factory=list)
    education: list[str] = field(default_factory=list)
    experience: list[str] = field(default_factory=list)
    # Why parsing failed (a short code such as ``timeout``; never document content).
    reason: str | None = None


def child_env() -> dict[str, str]:
    """The child's whole environment: only what Python needs to start. The API's secrets
    (service-role key, database URL, ...) are never inherited."""
    names = ("PATH", "SYSTEMROOT") if sys.platform == "win32" else ("PATH",)
    return {name: os.environ[name] for name in names if name in os.environ}


def worker_command(kind: str) -> list[str]:
    """argv of the child. A list (never a shell string); tests may replace this function."""
    return [
        sys.executable,
        "-I",
        str(WORKER_PATH),
        kind,
        str(MAX_PAGES),
        str(MAX_TEXT_CHARS),
        str(MAX_MEMORY_BYTES),
        str(int(TIMEOUT_SECONDS)),
    ]


def _decode(stdout: bytes) -> str:
    try:
        payload = json.loads(stdout)
    except ValueError as exc:
        raise ParserFailed("bad-output") from exc
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str):
        raise ParserFailed("bad-output")
    return text[:MAX_TEXT_CHARS]


async def _run_async(argv: Sequence[str], data: bytes, timeout: float) -> tuple[int, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=child_env(),
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(data), timeout)
    except BaseException:  # timeout or cancellation: never leave the child running
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    return proc.returncode if proc.returncode is not None else -1, stdout


def _run_blocking(argv: Sequence[str], data: bytes, timeout: float) -> tuple[int, bytes]:
    # subprocess.run kills the child when the timeout expires.
    completed = subprocess.run(  # noqa: S603 -- fixed argv, no shell
        list(argv),
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=timeout,
        check=False,
        env=child_env(),
    )
    return completed.returncode, completed.stdout


async def run_parser(data: bytes, content_type: str, *, timeout: float | None = None) -> str:
    """The Resume's text (at most ``MAX_TEXT_CHARS``), parsed in the sandboxed child.
    Raises :class:`ParserFailed` on any child failure."""
    kind = _KINDS.get(content_type)
    if kind is None:
        raise ParserFailed("unsupported-type")
    argv = worker_command(kind)
    limit = TIMEOUT_SECONDS if timeout is None else timeout
    try:
        try:
            code, stdout = await _run_async(argv, data, limit)
        except NotImplementedError:
            # An event loop without subprocess support (Windows' selector loop, which psycopg
            # needs): same child, same limits, run from a worker thread.
            code, stdout = await asyncio.to_thread(_run_blocking, argv, data, limit)
    except (TimeoutError, subprocess.TimeoutExpired) as exc:
        raise ParserFailed("timeout") from exc
    except OSError as exc:
        raise ParserFailed("spawn") from exc
    if code != 0:
        raise ParserFailed("exit")
    return _decode(stdout)


# --------------------------------------------------------------------------- interpretation


def _heading(line: str) -> str:
    return _WS.sub(" ", line).strip().rstrip(":").strip().casefold()


def _is_bullet(line: str) -> bool:
    return line.startswith(_BULLETS)


def _entries(lines: list[str]) -> list[str]:
    """Group a section's lines into entries: a blank line ends an entry, bullet lines join
    the current entry, and a plain line after a bullet starts a new one, unless it is the
    rest of the line before, split mid-sentence (spec-feed-quality: it starts in lower case,
    or the line before ends with a joiner such as "," or "and"): then it is re-joined."""
    entries: list[list[str]] = []
    current: list[str] = []
    last_was_bullet = False
    for raw in lines:
        line = _WS.sub(" ", raw).strip()
        if not line:
            if current:
                entries.append(current)
            current, last_was_bullet = [], False
            continue
        bullet = _is_bullet(line)
        if current and not bullet and _continues(current[-1], line):
            current[-1] = _joined(current[-1], line)
            continue
        if current and not bullet and last_was_bullet:
            entries.append(current)
            current = []
        current.append(line)
        last_was_bullet = bullet
    if current:
        entries.append(current)
    out: list[str] = []
    for entry in entries[:MAX_SECTION_ENTRIES]:
        text = "\n".join(entry)
        out.append(bounded_entry(text))
    return out


def split_sections(text: str) -> dict[Section, list[str]]:
    """Education and Experience entries (at most 20 per section, 300 characters each)."""
    collected: dict[Section, list[str]] = {"education": [], "experience": []}
    current: Section | None = None
    for line in text.splitlines():
        key = _heading(line)
        if key in SECTION_HEADINGS:
            current = SECTION_HEADINGS[key]
            # Separate entries of two headings mapped to the same section.
            collected[current].append("")
            continue
        if key in OTHER_HEADINGS:
            current = None
            continue
        if current is not None:
            collected[current].append(line)
    return {section: _entries(lines) for section, lines in collected.items()}


def interpret(text: str) -> ExtractionResult:
    """Pure: ``unreadable`` below 50 non-whitespace characters, else ``ready`` with skills
    and sections."""
    text = clean_text(text[:MAX_TEXT_CHARS])
    if len(_WS.sub("", text)) < MIN_READABLE_CHARS:
        return ExtractionResult(status="unreadable")
    sections = split_sections(text)
    return ExtractionResult(
        status="ready",
        skills=skills.sorted_ids(skills.normalize(text)),
        education=tidy_entries(sections["education"]),
        experience=tidy_entries(sections["experience"]),
    )


async def extract(data: bytes, content_type: str, *, timeout: float | None = None) -> ExtractionResult:
    """Parse and interpret. Never raises for a bad file: a parser failure is ``failed``."""
    try:
        text = await run_parser(data, content_type, timeout=timeout)
    except ParserFailed as exc:
        return ExtractionResult(status="failed", reason=str(exc))
    return interpret(text)
