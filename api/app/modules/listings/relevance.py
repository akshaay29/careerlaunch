"""Relevance filter for System-collected board and aggregator postings
(spec-multi-source-collection): keep the pool small and useful for its users, Indian students
looking for internships or entry-level tech roles in India (any work mode) or remote worldwide.

A posting is kept only when it passes all three checks; :func:`rejection` names the first one
that fails (``not_tech``, ``too_senior``, ``location``), for the run's ops counts. Every
list is a module constant so it can be tuned in one place. Matching is case-insensitive and
word-bounded.
"""

import re
from typing import Literal

Rejection = Literal["not_tech", "too_senior", "location"]

TECH_KEYWORDS: tuple[str, ...] = (
    "software", "sde", "swe", "engineer", "engineering", "developer", "programmer", "coder",
    "backend", "back end", "back-end", "frontend", "front end", "front-end", "full stack",
    "fullstack", "full-stack", "mobile", "android", "ios", "web", "ai", "ml",
    "machine learning", "deep learning", "data", "analytics", "devops", "sre",
    "site reliability", "cloud", "platform", "infrastructure", "security", "cyber",
    "cybersecurity", "qa", "quality assurance", "test", "tester", "testing", "sdet",
    "automation", "embedded", "firmware", "blockchain", "research scientist",
    "applied scientist", "llm", "nlp", "computer vision", "python", "java", "golang", "react",
    "node", "node.js",
)
# Titles that contain a tech keyword but are not student tech roles.
NOT_TECH_PHRASES: tuple[str, ...] = (
    "sales engineer", "solutions engineer", "solution engineer", "support engineer",
    "customer engineer", "field engineer", "pre-sales", "presales", "civil", "mechanical",
    "electrical", "hvac", "recruiter", "recruiting", "talent", "account executive",
    "account manager", "marketing", "marketer", "sales", "business development",
    "customer success", "legal", "counsel", "finance", "financial", "accountant",
    "accounting", "hr", "human resources", "designer", "content", "writer", "copywriter",
    "data entry", "annotation", "annotator", "tutor", "trainer", "ai training", "evaluator",
    "rater", "transcription", "video editor", "compliance", "interpreter", "translator",
)
# A title whose only tech word is "data" must also be one of these roles.
DATA_ROLE_WORDS: tuple[str, ...] = (
    "engineer", "scientist", "science", "analyst", "developer", "intern", "ml", "ai",
)

SENIOR_KEYWORDS: tuple[str, ...] = (
    "senior", "sr", "snr", "staff", "principal", "lead", "leader", "manager", "management",
    "director", "head", "vp", "vice president", "chief", "cto", "architect", "distinguished",
    "fellow", "expert", "specialist ii", "experienced",
)
# Level suffixes that mean beyond entry: "Engineer II", "SDE 3", "L5".
SENIOR_LEVEL = re.compile(
    r"\b(ii|iii|iv|v|2|3|4|5|l[3-9]|level\s*[2-9]|grade\s*[2-9])\b(?!\s*(months?|weeks?))",
    re.IGNORECASE,
)
JUNIOR_KEYWORDS: tuple[str, ...] = (
    "intern", "internship", "interns", "graduate", "grad", "new grad", "junior", "jr",
    "entry", "entry level", "entry-level", "associate", "trainee", "fresher", "freshers",
    "apprentice", "apprenticeship", "early career", "campus", "university", "student",
    "level 1", "i", "1",
)

INDIA_PLACES: tuple[str, ...] = (
    "india", "bengaluru", "bangalore", "mumbai", "pune", "hyderabad", "chennai", "delhi",
    "new delhi", "ncr", "gurgaon", "gurugram", "noida", "kolkata", "ahmedabad", "jaipur",
    "kochi", "cochin", "coimbatore", "chandigarh", "indore", "thiruvananthapuram",
    "trivandrum", "mysore", "mysuru", "nagpur", "visakhapatnam", "vizag", "bhubaneswar",
    "lucknow", "surat", "vadodara", "goa", "mohali", "navi mumbai", "thane",
)
WORLDWIDE_WORDS: tuple[str, ...] = (
    "worldwide", "anywhere", "global", "globally", "international", "any location",
    "all locations", "apac", "asia", "asia pacific", "asia-pacific", "south asia", "ist",
    "utc+5", "utc+05:30", "gmt+5:30",
)
# A remote posting naming one of these (and no India / worldwide / APAC word) is restricted
# to somewhere else.
RESTRICTED_REGIONS: tuple[str, ...] = (
    "us", "u.s.", "usa", "united states", "america", "americas", "north america", "canada",
    "uk", "united kingdom", "england", "ireland", "europe", "eu", "emea", "latam",
    "latin america", "south america", "brazil", "mexico", "argentina", "colombia", "germany",
    "france", "spain", "portugal", "italy", "netherlands", "poland", "romania", "sweden",
    "switzerland", "austria", "belgium", "denmark", "norway", "finland", "czech", "ukraine",
    "israel", "uae", "dubai", "saudi", "africa", "nigeria", "kenya", "egypt", "south africa",
    "australia", "new zealand", "japan", "korea", "china", "singapore", "philippines",
    "vietnam", "indonesia", "malaysia", "thailand", "pakistan", "bangladesh", "turkey",
    "est", "pst", "cet", "cst", "et", "pt",
    "new york", "san francisco", "seattle", "london", "berlin", "paris", "toronto",
    "vancouver", "amsterdam", "dublin", "austin", "boston", "chicago", "denver",
)
REMOTE_WORDS: tuple[str, ...] = ("remote", "work from home", "work-from-home", "wfh",
                                 "distributed")


def _pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = sorted((re.escape(w) for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w.])(" + "|".join(alternatives) + r")(?![\w])", re.IGNORECASE)


_TECH = _pattern(TECH_KEYWORDS)
_NOT_TECH = _pattern(NOT_TECH_PHRASES)
_DATA_ROLE = _pattern(DATA_ROLE_WORDS)
_SENIOR = _pattern(SENIOR_KEYWORDS)
_JUNIOR = _pattern(JUNIOR_KEYWORDS)
_INDIA = _pattern(INDIA_PLACES)
_WORLDWIDE = _pattern(WORLDWIDE_WORDS)
_RESTRICTED = _pattern(RESTRICTED_REGIONS)
_REMOTE = _pattern(REMOTE_WORDS)
# "Remote (US)" style regions are written in capitals; "us" as a lowercase word is too
# common ("join us") to count, so the two-letter codes must be upper-case.
_UPPER_CODES = re.compile(r"(?<![\w.])(US|USA|UK|EU|ET|PT)(?!\w)")


def is_tech(title: str) -> bool:
    if _NOT_TECH.search(title):
        return False
    matches = {m.group(0).casefold() for m in _TECH.finditer(title)}
    if not matches:
        return False
    if matches == {"data"} or matches == {"analytics"}:
        return bool(_DATA_ROLE.search(title))
    return True


def is_too_senior(title: str, *, entry_level: bool = False) -> bool:
    """A senior marker or a level beyond entry in the title. An explicit junior marker (or the
    source's own entry-level metadata) wins over a word like "lead" in a team name, but never
    over "senior"/"staff"/"principal"/a level suffix."""
    senior = {m.group(0).casefold() for m in _SENIOR.finditer(title)}
    hard = senior & {"senior", "sr", "snr", "staff", "principal", "director", "vp",
                     "vice president", "chief", "cto", "distinguished", "fellow", "head"}
    if hard or SENIOR_LEVEL.search(title):
        return True
    if senior and (entry_level or _JUNIOR.search(title)):
        return False
    return bool(senior)


def _restricted(text: str) -> bool:
    lowered_hits = {m.group(0).casefold() for m in _RESTRICTED.finditer(text)}
    lowered_hits -= {"us", "uk", "eu", "et", "pt", "est"}  # need the upper-case form
    return bool(lowered_hits) or bool(_UPPER_CODES.search(text)) or bool(
        re.search(r"(?<!\w)EST(?!\w)", text)
    )


def location_ok(location: str, title: str, *, remote: bool) -> bool:
    """India (any work mode), or remote that is worldwide / APAC / India friendly. Bare
    "Remote" with no region counts as unrestricted (a documented risk)."""
    if _INDIA.search(location) or _INDIA.search(title):
        return True
    is_remote = remote or bool(_REMOTE.search(location)) or bool(_REMOTE.search(title))
    if not is_remote:
        return False
    if _WORLDWIDE.search(location) or _WORLDWIDE.search(title):
        return True
    return not (_restricted(location) or _restricted(title))


def rejection(
    title: str, location: str, *, remote: bool = False, entry_level: bool = False
) -> Rejection | None:
    """Why a posting is not kept, or None when it is."""
    if not is_tech(title):
        return "not_tech"
    if is_too_senior(title, entry_level=entry_level):
        return "too_senior"
    if not location_ok(location, title, remote=remote):
        return "location"
    return None
