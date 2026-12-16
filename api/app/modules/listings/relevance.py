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

from app.modules.listings.places import INDIA_PLACES, is_india, word_pattern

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
# Titles that are never student tech roles, whatever else they say.
NOT_TECH_ROLES: tuple[str, ...] = (
    "sales engineer", "solutions engineer", "solution engineer", "support engineer",
    "customer engineer", "field engineer", "pre-sales", "presales", "civil", "mechanical",
    "electrical", "hvac", "recruiter", "recruiting", "talent", "account executive",
    "account manager", "data entry", "annotation", "annotator", "tutor", "trainer",
    "ai training", "evaluator", "rater", "transcription", "video editor", "interpreter",
    "translator", "writer", "copywriter", "security guard", "guard",
)
# Business domains that make a title not tech, unless it also names a strong engineering
# role ("Software Engineer, Financial Systems" is kept; "Financial Analyst" is not).
NOT_TECH_DOMAINS: tuple[str, ...] = (
    "marketing", "marketer", "sales", "business development", "customer success", "legal",
    "counsel", "finance", "financial", "accountant", "accounting", "hr", "human resources",
    "designer", "content", "compliance",
)
NOT_TECH_PHRASES: tuple[str, ...] = (*NOT_TECH_ROLES, *NOT_TECH_DOMAINS)
STRONG_ROLE_WORDS: tuple[str, ...] = (
    "engineer", "developer", "sde", "swe", "sdet", "programmer",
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
# Never overridden by a junior marker.
HARD_SENIOR: frozenset[str] = frozenset(
    {"senior", "sr", "snr", "staff", "principal", "director", "vp", "vice president", "chief",
     "cto", "distinguished", "fellow", "head"}
)
# Overridden by a junior marker or the source's entry-level metadata ("Tech Lead Intern").
JUNIOR_OVERRIDABLE: frozenset[str] = frozenset({"lead", "leader"})
# Level markers that mean beyond entry: "Engineer II", "SDE 3", "L5", "Level 2". A bare
# number or roman numeral is a level only right after a role noun ("SDE 3", "Engineer-II")
# or at the end of the title ("Software Engineer, Backend II"), and never in a range, a count
# ("3 openings"), a version ("Python 3") or a name ("Tier 2 support"): see :func:`_level`.
_EXPLICIT_LEVEL = {
    3: re.compile(r"\b(l[3-9]|level\s*[2-9]|grade\s*[2-9])\b", re.IGNORECASE),
    4: re.compile(r"\b(l[4-9]|level\s*[2-9]|grade\s*[2-9])\b", re.IGNORECASE),
}
_BARE_LEVEL = re.compile(r"\b(ii|iii|iv|v|[2-5])\b", re.IGNORECASE)
LEVEL_ROLE_WORDS: frozenset[str] = frozenset(
    {"engineer", "developer", "sde", "swe", "sdet", "programmer", "analyst", "scientist",
     "consultant", "specialist", "administrator", "architect", "designer", "tester",
     "technician"}
)
# Words a trailing number counts, versions or names ("Shift 2", "Python 3", "Unity 5").
NOT_LEVEL_WORDS: frozenset[str] = frozenset(
    {"shift", "phase", "batch", "round", "tier", "wave", "cohort", "class", "team", "unit",
     "group", "zone", "sector", "block", "floor", "plant", "line", "day", "week", "month",
     "year", "version", "ver", "release", "gen", "generation", "part", "pod", "squad",
     "office", "web", "python", "unity", "java", "angular", "vue", "html", "css", "c", "net",
     "php", "perl", "ruby", "swift", "ios", "android", "windows", "rails", "django", "spring",
     "vision", "pro", "max", "plus", "season", "slot", "level", "grade"}
)
_RANGE_AFTER = re.compile(r"^\s*(\+|%|[-–]\s*\d|to\s+\d|\.\d)", re.IGNORECASE)
_RANGE_BEFORE = re.compile(r"\d\s*(?:[-–/]|to)\s*$", re.IGNORECASE)
_COUNT_AFTER = re.compile(
    r"^\s*\)?\s*(years?|yrs?|y\b|openings?|positions?|posts?|vacanc|roles?|seats?|"
    r"heads?\b|members?|teams?|support|months?|weeks?|days?|hours?|shifts?|nos?\b)",
    re.IGNORECASE,
)
_WORD_BEFORE = re.compile(r"([\w#+.]+)([\s\-–]*)$")
_TRAILING_PARENS = re.compile(r"\s*\([^()]*\)\s*$")
# "Senior Year", "Final Year" (a student's year) and "Head Office" (a place) are not ranks.
_NOT_A_RANK = re.compile(r"\b(senior|final)\s+year\b|\bhead\s+office\b", re.IGNORECASE)


def _level(text: str, *, min_l: int) -> str | None:
    """The first level marker in ``text`` as written, or None; ``L<min_l>`` and up count."""
    text = _DECIMAL.sub(" ", text)
    explicit = _EXPLICIT_LEVEL[min_l].search(text)
    if explicit:
        return explicit.group(0)
    for m in _BARE_LEVEL.finditer(text):
        before, after = text[: m.start()], text[m.end():]
        if _RANGE_AFTER.match(after) or _RANGE_BEFORE.search(before) or _COUNT_AFTER.match(after):
            continue
        prev = _WORD_BEFORE.search(before)
        word = prev.group(1).casefold().strip(".") if prev else ""
        if word in LEVEL_ROLE_WORDS:
            return m.group(0)  # "SDE 3", "Engineer II", "SDE-2"
        rest = _TRAILING_PARENS.sub("", after).strip(" .,;:-–|")
        if rest or not word or word in NOT_LEVEL_WORDS or re.search(r"[#+\d]", word):
            continue
        if _TECH.fullmatch(word) or before.rstrip().endswith("("):
            continue
        return m.group(0)  # "Software Engineer, Backend II"
    return None


_DECIMAL = re.compile(r"\d+\.\d+")  # "Web 3.0" is not level 3
JUNIOR_KEYWORDS: tuple[str, ...] = (
    "intern", "internship", "interns", "graduate", "grad", "new grad", "junior", "jr",
    "entry", "entry level", "entry-level", "associate", "trainee", "fresher", "freshers",
    "apprentice", "apprenticeship", "early career", "early careers", "campus", "university",
    "student", "level 1",
    # spec-personal-sources: programme and graduate phrasings of entry-level roles.
    "new college grad", "new college graduate", "new college graduates", "new graduate",
    "new graduates", "university graduate", "university graduates",
    "leadership development program", "leadership development programme", "ldp",
)
INTERN_WORDS: tuple[str, ...] = ("intern", "internship", "interns")

# Regions that include India: a remote posting naming one is kept.
INDIA_REGION_WORDS: tuple[str, ...] = (
    "apac", "asia", "asia pacific", "asia-pacific", "south asia", "ist", "utc+5",
    "utc+05:30", "utc+5:30", "gmt+5:30", "gmt+05:30",
)
# Unrestricted remote, read from the location only and only after the restricted check
# ("Anywhere in the US" is restricted).
WORLDWIDE_WORDS: tuple[str, ...] = (
    "worldwide", "anywhere", "global", "globally", "international", "any location",
    "all locations", "anywhere in the world",
)
US_STATES: tuple[str, ...] = (
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa",
    "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "north carolina", "north dakota", "ohio",
    "oklahoma", "oregon", "pennsylvania", "rhode island", "south carolina", "south dakota",
    "tennessee", "texas", "utah", "vermont", "virginia", "washington", "west virginia",
    "wisconsin", "wyoming",
)
# A remote posting naming one of these (and no India / APAC word) is restricted to
# somewhere else.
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
    *US_STATES,
)
REMOTE_WORDS: tuple[str, ...] = ("remote", "work from home", "work-from-home", "wfh",
                                 "distributed")
# Words a remote location segment may hold without naming a place.
NEUTRAL_WORDS: tuple[str, ...] = (
    "hybrid", "on-site", "onsite", "flexible", "fully", "100%", "first", "remote-first",
    "friendly", "only", "based", "timezone", "timezones", "time zone", "time zones", "team",
    "in", "the", "world", "from", "of", "and", "or", "any", "location", "locations", "job",
)

_pattern = word_pattern
_TECH = _pattern(TECH_KEYWORDS)
_NOT_TECH_ROLES = _pattern(NOT_TECH_ROLES)
_NOT_TECH_DOMAINS = _pattern(NOT_TECH_DOMAINS)
_STRONG_ROLE = _pattern(STRONG_ROLE_WORDS)
_DATA_ROLE = _pattern(DATA_ROLE_WORDS)
_SENIOR = _pattern(SENIOR_KEYWORDS)
_JUNIOR = _pattern(JUNIOR_KEYWORDS)
_INTERN = _pattern(INTERN_WORDS)
_INDIA_REGION = _pattern(INDIA_REGION_WORDS)
_WORLDWIDE = _pattern(WORLDWIDE_WORDS)
_RESTRICTED = _pattern(RESTRICTED_REGIONS)
_REMOTE = _pattern(REMOTE_WORDS)
_NEUTRAL = _pattern(NEUTRAL_WORDS)
# "Remote (US)" style regions are written in capitals; "us" as a lowercase word is too
# common ("join us") to count, so the short codes must be upper-case. "(PT)" in a title is
# part-time, not Pacific time.
_UPPER_CODES = re.compile(
    r"(?<![\w.])(US|USA|UK|EU|EST)(?!\w)|(?<![\w.(])(ET|PT)(?![\w)])"
)
_CASE_SENSITIVE = frozenset({"us", "uk", "eu", "et", "pt", "est"})
# "Raleigh, NC": a trailing upper-case state / province code.
_STATE_CODE = re.compile(r",\s*[A-Z]{2}\s*$")
_SEGMENT_SPLIT = re.compile(r"[;,/|()\[\]]|\s[-–—]\s|\s[-–—]|[-–—]\s")


def is_tech(title: str) -> bool:
    if _NOT_TECH_ROLES.search(title):
        return False
    if _NOT_TECH_DOMAINS.search(title) and not _STRONG_ROLE.search(title):
        return False
    matches = {m.group(0).casefold() for m in _TECH.finditer(title)}
    if not matches:
        return False
    if matches == {"data"} or matches == {"analytics"}:
        return bool(_DATA_ROLE.search(title))
    return True


def is_too_senior(title: str, *, entry_level: bool = False) -> bool:
    """A senior marker or a level beyond entry in the title (:func:`_level`, L3 and up).
    "Lead"/"leader" give way to an explicit junior marker or the source's entry-level
    metadata; any other soft senior word ("manager", "architect") and a level give way only to
    "intern"; "senior"/"staff"/"principal" never do."""
    text = _NOT_A_RANK.sub(" ", title)
    senior = {m.group(0).casefold() for m in _SENIOR.finditer(text)}
    if senior & HARD_SENIOR:
        return True
    if _INTERN.search(text):
        return False
    if _level(text, min_l=3):
        return True
    if not senior:
        return False
    if senior <= JUNIOR_OVERRIDABLE and (entry_level or _JUNIOR.search(text)):
        return False
    return True


# spec-fresher-polish: the feed's seniority rule for a Fresher-level Student. The same words
# and level rule as ingest, but L3 is a new-grad level at large companies, so only L4 and up
# count.
FEED_MIN_L = 4


def _without_company(title: str, company: str) -> str:
    """``title`` with the company's own name removed ("Engineer at LeadSquared", "Associate,
    Senior Living Co."), so a word of the name never counts as a marker. A name that is
    itself a single marker word ("Staff", "Lead") is kept: the title's own word wins."""
    name = " ".join(company.split())
    if len(name) < 2 or _SENIOR.fullmatch(name):
        return title
    words = r"\s+".join(re.escape(w) for w in name.split())
    return re.sub(rf"(?<!\w){words}(?!\w)", " ", title, flags=re.IGNORECASE)


def senior_marker(title: str, company: str = "") -> str | None:
    """The seniority marker of a title for a Fresher-level Student (spec-fresher-polish), as
    written ("Senior", "Lead", "II", "L5"), or None. The rules of :func:`is_too_senior`
    without the source's metadata, with levels from L4, read on the title without the
    company's name."""
    text = _NOT_A_RANK.sub(" ", _without_company(title or "", company or ""))
    hard = [m for m in _SENIOR.finditer(text) if m.group(0).casefold() in HARD_SENIOR]
    if hard:
        return hard[0].group(0)
    if _INTERN.search(text):
        return None  # "Data Analyst Intern 4", "Tech Lead Intern": an intern role
    level = _level(text, min_l=FEED_MIN_L)
    if level:
        return level
    soft = list(_SENIOR.finditer(text))
    if not soft:
        return None
    words = {m.group(0).casefold() for m in soft}
    if words <= JUNIOR_OVERRIDABLE and _JUNIOR.search(text):
        return None
    return soft[0].group(0)


def _restricted(text: str) -> bool:
    hits = {m.group(0).casefold() for m in _RESTRICTED.finditer(text)} - _CASE_SENSITIVE
    return bool(hits) or bool(_UPPER_CODES.search(text))


def _names_a_place(location: str) -> bool:
    """A remote location with a concrete place in it ("Remote; Raleigh, NC")."""
    if any(_STATE_CODE.search(part) for part in location.split(";")):
        return True
    for segment in _SEGMENT_SPLIT.split(location):
        rest = _NEUTRAL.sub(" ", _WORLDWIDE.sub(" ", _REMOTE.sub(" ", segment)))
        if re.search(r"[^\W\d_]", rest):
            return True
    return False


def location_ok(location: str, title: str, *, remote: bool, india_board: bool = False) -> bool:
    """India (any work mode), or remote that is India / APAC friendly or unrestricted.

    Order matters: India, then India-including regions, then the restricted check, and only
    then the worldwide words ("Remote - Anywhere in the US" is restricted). A remote location
    naming any other concrete place is restricted. Bare "Remote" with no region counts as
    unrestricted (a documented risk). A blank location on an Indian company's board counts
    as India."""
    if is_india(location) or is_india(title):
        return True
    if india_board and not location.strip():
        return True
    is_remote = remote or bool(_REMOTE.search(location)) or bool(_REMOTE.search(title))
    if not is_remote:
        return False
    if _INDIA_REGION.search(location):
        return True
    if _restricted(location) or _restricted(title) or _names_a_place(location):
        return False
    return True


def rejection(
    title: str,
    location: str,
    *,
    remote: bool = False,
    entry_level: bool = False,
    india_board: bool = False,
) -> Rejection | None:
    """Why a posting is not kept, or None when it is."""
    if not is_tech(title):
        return "not_tech"
    if is_too_senior(title, entry_level=entry_level):
        return "too_senior"
    if not location_ok(location, title, remote=remote, india_board=india_board):
        return "location"
    return None


__all__ = [
    "INDIA_PLACES", "Rejection", "is_tech", "is_too_senior", "location_ok", "rejection",
    "senior_marker",
]
