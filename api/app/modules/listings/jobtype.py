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

spec-fresher-polish: a title naming a contract role ("Contractor", "Contract", "Contractual",
never "smart contract") is ``contract``, whatever the source said.
"""

import re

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
# spec-fresher-polish: "Contract", "Contractor", "Contractual" in a title; never a blockchain
# "smart contract".
_CONTRACT = re.compile(
    r"(?<!smart )(?<![\w-])(?:contract|contractor|contractors|contractual)(?![\w])",
    re.IGNORECASE,
)


def title_says_contract(title: str) -> bool:
    """Whether ``title`` names a contract role ("Marketing Engineer Contractor")."""
    return bool(title) and bool(_CONTRACT.search(" ".join(title.split())))


def infer_job_type(title: str, job_type: str | None) -> str | None:
    """The job type to store: ``contract`` for a contract title, whatever the source said
    (spec-fresher-polish: never an internship); ``internship`` for an intern title whose
    source gave none or said full-time; else ``job_type`` unchanged."""
    if title_says_contract(title):
        return CONTRACT
    if job_type is not None and job_type != FULL_TIME:
        return job_type
    return INTERNSHIP if title_says_internship(title) else job_type


def infer_for_source(source: str, title: str, job_type: str | None) -> str | None:
    """:func:`infer_job_type`, except a Student's own manual Listing keeps its type."""
    if source == MANUAL_SOURCE:
        return job_type
    return infer_job_type(title, job_type)
