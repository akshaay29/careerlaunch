"""Cross-source duplicate detection (spec-multi-source-collection).

The same job is often on LinkedIn, an aggregator and the company's own board under different
URLs. :func:`fingerprint` is a conservative exact key, ``company|title|bucket``:

* company: accents stripped, case-folded, punctuation to spaces, trailing legal suffixes
  ("Inc", "Pvt Ltd", "GmbH"...) dropped;
* title: the same folding, minus a trailing work-mode / India-location qualifier
  ("(Remote)", "- Bengaluru");
* bucket: ``remote``, the canonical Indian city (``bangalore`` = ``bengaluru``), ``in``
  (India, no city) or the first location segment.

There is no synonym folding ("SDE I" is not "Software Development Engineer 1"): a false merge
would hide a real, different job, which is worse than showing a duplicate. A blank (or unnamed)
company or title gives no fingerprint (no cross-source dedupe for that draft).

Precedence decides which copy is kept: the company's own board (ATS) over an aggregator over
LinkedIn. ``manual`` (a Student's own job) never takes part.
"""

import re
import unicodedata

from app.modules.listings import places
from app.ports.source_adapter import NO_COMPANY_LABEL

ATS_PRECEDENCE = 3
AGGREGATOR_PRECEDENCE = 2
LINKEDIN_PRECEDENCE = 1
SOURCE_PRECEDENCE: dict[str, int] = {
    "greenhouse": ATS_PRECEDENCE,
    "lever": ATS_PRECEDENCE,
    "ashby": ATS_PRECEDENCE,
    "smartrecruiters": ATS_PRECEDENCE,
    "workable": ATS_PRECEDENCE,
    "remoteok": AGGREGATOR_PRECEDENCE,
    "himalayas": AGGREGATOR_PRECEDENCE,
    "jobicy": AGGREGATOR_PRECEDENCE,
    "linkedin": LINKEDIN_PRECEDENCE,
    "naukri": LINKEDIN_PRECEDENCE,
    "wellfound": LINKEDIN_PRECEDENCE,
    "indeed": LINKEDIN_PRECEDENCE,
    "unstop": LINKEDIN_PRECEDENCE,
}
MAX_FINGERPRINT_CHARS = 400

LEGAL_SUFFIXES: frozenset[str] = frozenset(
    {
        "inc", "incorporated", "llc", "llp", "ltd", "limited", "pvt", "private", "corp",
        "corporation", "co", "company", "gmbh", "plc", "sa", "bv", "ag", "pte", "pty", "sas",
        "srl", "oy", "ab", "as",
    }
)
_PUNCT = re.compile(r"[^\w\s]+")
_SPACE = re.compile(r"\s+")
_WORK_MODE = r"remote|hybrid|on[\s-]?site|onsite|wfh|work from home"
_INDIA_PLACES = "|".join(
    re.escape(p) for p in sorted(places.INDIA_PLACES, key=len, reverse=True)
)
# A trailing "(Remote)", "- Remote", ", Bengaluru", "(Hybrid - Pune)" qualifier.
_TITLE_QUALIFIER = re.compile(
    rf"\s*(?:[\(\[]\s*(?:{_WORK_MODE}|{_INDIA_PLACES})[^\)\]]*[\)\]]"
    rf"|\s*[-–—|,]\s*(?:{_WORK_MODE}|{_INDIA_PLACES})\b.*)\s*$",
    re.IGNORECASE,
)
_REMOTE = re.compile(r"\b(?:remote|work from home|wfh)\b", re.IGNORECASE)


def _fold(value: str) -> str:
    text = unicodedata.normalize("NFKD", value)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = _PUNCT.sub(" ", text)
    return _SPACE.sub(" ", text).strip()


def normalize_company(company: str) -> str:
    words = _fold(company).split()
    while len(words) > 1 and words[-1] in LEGAL_SUFFIXES:
        words.pop()
    return " ".join(words)


def normalize_title(title: str) -> str:
    stripped = title.strip()
    for _ in range(2):  # "Engineer (Remote) - Bengaluru"
        stripped = _TITLE_QUALIFIER.sub("", stripped).strip()
    return _fold(stripped or title)


def location_bucket(location: str) -> str:
    if _REMOTE.search(location):
        return "remote"
    if places.is_india(location):
        return places.india_city(location) or "in"
    first = location.split(";")[0].split(",")[0]
    return _fold(first)


def fingerprint(company: str, title: str, location: str) -> str | None:
    """The cross-source key, or None when company or title is blank."""
    normalized_company = normalize_company(company)
    normalized_title = normalize_title(title)
    if not normalized_company or not normalized_title:
        return None
    if normalized_company == normalize_company(NO_COMPANY_LABEL):
        # An unnamed employer: two of them are different companies (spec-indeed-source).
        return None
    key = f"{normalized_company}|{normalized_title}|{location_bucket(location)}"
    return key[:MAX_FINGERPRINT_CHARS]


def precedence(source: str) -> int | None:
    """The source's dedupe precedence; None for a source that never dedupes (manual)."""
    return SOURCE_PRECEDENCE.get(source)
