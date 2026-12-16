"""Internship inferred from the title (spec-feed-quality). Pure: no I/O.

Sources often send an intern posting with no job type, or as full-time (TraceLink "Software
Engineer Intern" has none; Olentra "Software Engineer Intern" says Full-time), so the feed's
Internship chip missed them. :func:`infer_job_type` reads the title and makes the Listing an
``internship`` when the source gave no type or said ``full_time`` and the title names an
intern role: intern, interns, internship(s), "summer analyst / associate / intern",
"industrial training". It is conservative; a wrong "internship" hides a real job from
full-time seekers:

* terms are word-bounded ("internal", "international" never match);
* a negated term is skipped: "non-intern", "ex-intern", "post-internship",
  "pre-internship" (read on the raw title, before any cut);
* "intern" naming a programme feature is skipped: "intern conversion", "intern converts",
  "intern platform", "intern to full time";
* a title with a staff word anywhere ("Manager, Interns", "Campus Hiring - Interns",
  "Recruiter (Interns)", "Senior Engineer - Mentor Interns") is a staff role, as is one the
  levels extractor reads as running the programme ("Head of Interns", "Internship Program
  Manager", :func:`levels.title_names_role`);
* trainee, apprentice, graduate / management trainee, GET and MT never infer: in India they
  are usually permanent full-time roles;
* a Student's own manual Listing is never retyped (:func:`infer_for_source`), and any other
  type the source gave is kept.

spec-fresher-polish: a title naming a contract role is ``contract``, whatever the source
said, unless it names an intern role ("Intern - 6 month contract" is an internship). Only
role phrases count: "Contractor", "Contractual", "(Contract)", "- Contract", "Contract to
hire", "Contract role / position / basis"; never "Contract Management Analyst" or "Smart
Contract Developer". A ``contract`` Listing counts as full-time for the job-type filters
(:func:`with_contract`).
"""

import re
from collections.abc import Iterable

from app.modules.listings import levels
from app.ports.source_adapter import MANUAL_SOURCE

INTERNSHIP = "internship"
FULL_TIME = "full_time"

_STRONG = re.compile(
    r"(?<![\w-])(?:intern|interns|internship|internships|summer (?:analyst|associate|intern)s?|"
    r"industrial training)(?!\w)",
    re.IGNORECASE,
)
# "non-intern", "ex intern", "post-internship", "pre internship": the term is negated.
_NEGATED = re.compile(r"\b(?:non|ex|post|pre)[\s-]*$", re.IGNORECASE)
# "intern conversion", "intern converts", "intern platform", "intern to full time".
_FEATURE_AFTER = re.compile(
    r"^\s*[-–:]?\s*(?:conversions?|converts?|converted|platforms?|"
    r"to (?:a )?(?:full[\s-]?time|fte|permanent)\b)",
    re.IGNORECASE,
)
# Anywhere in the title: the role runs, recruits or mentors interns.
_STAFF_ANYWHERE = re.compile(
    r"\b(?:managers?|recruiters?|recruiting|recruitment|hiring|mentors?|mentoring|"
    r"coordinators?|director|head|supervisors?|talent acquisition|campus relations)\b",
    re.IGNORECASE,
)


def title_says_internship(title: str) -> bool:
    """Whether ``title`` names an intern role (module docstring)."""
    if not title or _STAFF_ANYWHERE.search(title):
        return False
    found = False
    for match in _STRONG.finditer(title):
        if _NEGATED.search(title[: match.start()]):
            continue
        if _FEATURE_AFTER.search(title[match.end() :]):
            continue
        found = True
    return found and levels.title_names_role(title, _STRONG)


CONTRACT = "contract"
# spec-fresher-polish: contract role phrases only (module docstring).
_DURATION = r"(?:\d+\s*[-–]?\s*)?(?:months?|mos?|years?|yrs?|weeks?)"
_CONTRACT = re.compile(
    r"\bcontractors?\b"
    r"|\bcontractual\b"
    r"|\bcontract[\s-]+to[\s-]+(?:hire|perm|permanent)\b"
    r"|\b(?:contract)\s+(?:roles?|positions?|basis|jobs?|assignments?|openings?)\b"
    # "(Contract)", "[Contract, 6 months]", "(6 month contract)"
    rf"|[(\[]\s*(?:{_DURATION}\s+)?contract(?:\s*[-–:,/]?\s*(?:{_DURATION}|role|basis))?"
    r"\s*[)\]]"
    # "Data Engineer - Contract", "Engineer | Contract (6 months)", "Engineer, Contract"
    r"|(?:^|\s[-–—|]|[,:|])\s*(?:\d+\s*[-–]?\s*months?\s+)?contract\s*(?=$|[-–—|,(\[])",
    re.IGNORECASE,
)


def title_says_contract(title: str) -> bool:
    """Whether ``title`` names a contract role ("Marketing Engineer Contractor")."""
    return bool(title) and bool(_CONTRACT.search(" ".join(title.split())))


def infer_job_type(title: str, job_type: str | None) -> str | None:
    """The job type to store: ``internship`` for an intern title whose source gave none,
    full-time or contract; ``contract`` for another contract title, whatever the source said;
    else ``job_type`` unchanged."""
    intern = title_says_internship(title)
    if intern and job_type in (None, FULL_TIME, CONTRACT):
        return INTERNSHIP
    if title_says_contract(title) and not intern:
        return CONTRACT
    return job_type


def with_contract(job_types: Iterable[str]) -> list[str]:
    """``job_types`` for a filter: ``contract`` rides along with ``full_time`` (a contract role
    is still a full-time job for a Student who asked for one)."""
    types = list(dict.fromkeys(job_types))
    if FULL_TIME in types and CONTRACT not in types:
        types.append(CONTRACT)
    return types


def infer_for_source(source: str, title: str, job_type: str | None) -> str | None:
    """:func:`infer_job_type`, except a Student's own manual Listing keeps its type."""
    if source == MANUAL_SOURCE:
        return job_type
    return infer_job_type(title, job_type)
