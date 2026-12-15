"""Internship inferred from the title (spec-feed-quality). Pure: no I/O.

Sources often send an intern posting with no job type, or as full-time (TraceLink "Software
Engineer Intern" has none; Olentra "Software Engineer Intern" says Full-time), so the feed's
Internship chip missed them. :func:`infer_job_type` reads the title:

* **strong** terms (intern, interns, internship(s), "summer analyst / associate / intern",
  "industrial training") make the Listing an ``internship`` when the source gave no type or
  said ``full_time``;
* **weak** terms (trainee, apprentice, apprenticeship) only fill a missing type: Indian
  trainee and apprentice programmes are often full-time jobs, and the source's label wins.

Terms are word-bounded ("internal", "international" never match), and a term that names who
the role serves is skipped ("Head of Interns", "Intern Recruiter", "Internship Program
Manager"): the levels extractor's role-marker rule (:func:`levels.title_names_role`). Any
other type the source gave (``part_time``, ``contract``...) is kept.
"""

import re

from app.modules.listings import levels

INTERNSHIP = "internship"
FULL_TIME = "full_time"

_STRONG = re.compile(
    r"\b(?:intern|interns|internship|internships|summer (?:analyst|associate|intern)s?|"
    r"industrial training)\b",
    re.IGNORECASE,
)
_WEAK = re.compile(
    r"\b(?:trainee|trainees|apprentice|apprentices|apprenticeship|apprenticeships)\b",
    re.IGNORECASE,
)


def title_says_internship(title: str) -> bool:
    """A strong intern term in ``title`` that is the role itself."""
    return levels.title_names_role(title, _STRONG)


def infer_job_type(title: str, job_type: str | None) -> str | None:
    """The job type to store: ``internship`` for an intern title whose source gave none or
    said full-time (a trainee or apprentice title only when it gave none); else
    ``job_type`` unchanged."""
    if job_type == INTERNSHIP or (job_type is not None and job_type != FULL_TIME):
        return job_type
    if title_says_internship(title):
        return INTERNSHIP
    if job_type is None and levels.title_names_role(title, _WEAK):
        return INTERNSHIP
    return job_type
