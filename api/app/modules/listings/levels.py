"""Experience level and graduation batch of a Listing (spec-experience-and-batch-filter).

:func:`extract` reads the title, the description and the source's own seniority label once,
at ingest, and returns :class:`Levels`: the minimum and maximum years of experience the
role asks for and the graduation batches it is open to. Only those numbers are stored; the
description never is (AD-7). Pure and deterministic: regular expressions only, no I/O.

Experience
    A numeric phrase ("0-2 years", "2+ yrs", "at least 3 years", "minimum 1 year", "up to 2
    years", "6 months") counts only when it is tied to experience: an experience word just
    after it ("3 years of professional experience") or just before it ("Experience: 2-4
    yrs"), or "years in/as" a role or field ("2+ years in software development"). Company
    history ("founded 10 years ago", "a 2-year contract", "5 years of growth", "we have 12
    years of experience") never counts, nor does a minimum over 15. When several phrases
    count, the smallest minimum wins among the plain ones, then among sub-requirements
    ("including 2+ years with Kubernetes"), then among preferred ones ("3 years is a plus"):
    postings state the role's requirement once and add skill-specific years that are the
    same or higher, so the smallest is the role's floor.

    Zero markers. Strong ones (an intern / trainee / apprentice / fresher title, an
    internship job type, a positive "fresher(s)", "no experience required") set the minimum
    to 0 whatever the numbers say. Weak ones ("entry level", "new grad", "recent graduate",
    "early career", the source's "Entry level" / "Internship" label) apply only when no
    number counted. A negated marker ("not for freshers") or one about other people
    ("mentor new grads") never counts.

Batches
    Years 2015-2035 next to a batch, passing-out, graduation or degree word: "2025 batch",
    "2024/2025/2026 batch", "2025-26 batch", "batch of 2026", "class of 2026", "graduating
    in 2026", "2025 passouts", "B.Tech 2025", "YOP 2025". Ranges expand ("2024-2026").

:func:`extract_from_lexemes` reads a Listing stored before this module existed: its
``search_doc`` keeps the description's English stems with their positions, and
:func:`lexeme_text` rebuilds an approximate word stream from them.
"""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

# A required minimum above this is not a student-relevant requirement (or not one at all).
MAX_MIN_YEARS = 15
MAX_MAX_YEARS = 20
FIRST_BATCH = 2015
LAST_BATCH = 2035
MAX_BATCHES = 10


@dataclass(frozen=True)
class Levels:
    """``experience_min_years`` None means not stated (and then the max is None too).
    ``eligible_batches`` empty means no batch information."""

    experience_min_years: int | None = None
    experience_max_years: int | None = None
    eligible_batches: tuple[int, ...] = ()


UNKNOWN = Levels()

_I = re.IGNORECASE

# --------------------------------------------------------------------------- text helpers

# Abbreviations whose dot is not a sentence end ("min. 2 yrs", "e.g. 2 years").
_ABBREVIATIONS = re.compile(
    r"\b(min|max|exp|yrs?|approx|incl|e\.g|i\.e|no|vs|etc|sr|jr|b\.e|m\.e|b\.tech|m\.tech|"
    r"b\.sc|m\.sc|b\.com|b\.arch)\.",
    _I,
)
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|[\r\n]+|[•▪●◦■□►]|\s\|\s")
_WORD = re.compile(r"[\w+#'’.-]+")


def _sentences(text: str) -> list[str]:
    text = _ABBREVIATIONS.sub(lambda m: m.group(1).replace(".", ""), text)
    return [s.strip() for s in _SENTENCE_END.split(text) if s and s.strip()]


def _last_words(text: str, n: int) -> str:
    return " ".join(_WORD.findall(text)[-n:])


def _first_words(text: str, n: int) -> str:
    return " ".join(_WORD.findall(text)[:n])


# --------------------------------------------------------------------------- experience

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10,
}
_N = r"(\d{1,2}(?:\.\d+)?|" + "|".join(_NUMBER_WORDS) + r")"
# A number on its own: not part of a longer number, a version ("3.12") or a word ("3rd").
_NUM = r"(?<![\w.])" + _N + r"(?![\w])"
_UNIT = r"(?:years?|yrs?|yr\(s\)|year\(s\)|yoe)\b"
_MONTHS = r"months?\b"
_TO = r"\s*(?:-|–|—|to|~)\s*"

# (kind, pattern). Earlier kinds win an overlap.
_EXPERIENCE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("range", re.compile(_NUM + _TO + _NUM + r"\s*\+?\s*" + _UNIT, _I)),
    ("range_months", re.compile(_NUM + _TO + _NUM + r"\s*" + _MONTHS, _I)),
    (
        "at_least",
        re.compile(
            r"\b(?:at\s*least|atleast|minimum(?:\s+of)?|min|more\s+than|over|greater\s+than|"
            r"no\s+less\s+than|not\s+less\s+than)\s*" + _NUM + r"\s*\+?\s*-?\s*" + _UNIT,
            _I,
        ),
    ),
    (
        "up_to",
        re.compile(
            r"\b(?:up\s*to|upto|less\s+than|under|maximum(?:\s+of)?|max|not\s+more\s+than|"
            r"no\s+more\s+than|below)\s*" + _NUM + r"\s*-?\s*" + _UNIT,
            _I,
        ),
    ),
    (
        "plus",
        re.compile(
            _NUM + r"\s*\+\s*" + _UNIT + r"|" + _NUM + r"\s*-?\s*" + _UNIT
            + r"\s*(?:\+|or\s+more|or\s+above|and\s+above|plus\b|or\s+greater)",
            _I,
        ),
    ),
    ("single", re.compile(_NUM + r"\s*-?\s*" + _UNIT, _I)),
    ("months", re.compile(_NUM + r"\s*-?\s*" + _MONTHS, _I)),
)

_EXPERIENCE_AFTER = re.compile(
    r"^(?:of\s+|in\s+)?(?:[\w/+#.’'-]+\s+){0,5}?(?:experience|exp|expertise|yoe|professional|"
    r"industry|industrial|hands-on|hands|relevant|work\s+history|working\s+experience|"
    r"post-qualification|post\s+qualification)\b",
    _I,
)
_EXPERIENCE_BEFORE = re.compile(
    r"\b(?:experience|exp|experienced|yoe)\b(?:\s+\S+){0,5}\s*$", _I
)
_IN_AS_ROLE = re.compile(
    r"^(?:in|as|within|on)\s+(?:an?\s+|the\s+)?(?:[\w/+#.’'-]+\s+){0,3}?"
    r"(?:roles?|positions?|development|developer|engineering|engineer|programming|software|"
    r"coding|field|domain|industry|similar|related|relevant|tech|technology|it|backend|"
    r"frontend|full[\s-]?stack|data|devops|cloud|testing|qa|analytics|ml|ai|product|"
    r"startups?|companies|company|teams?|web|mobile|android|ios|security|sde|swe)\b",
    _I,
)
# Words right after the years that make them something other than experience.
_NOT_EXPERIENCE_AFTER = re.compile(
    r"^(?:\(s\)\s*)?(?:old|ago|contract|bond|agreement|commitment|warranty|programs?|"
    r"programmes?|degrees?|course|courses|plan|roadmap|anniversary|history|journey|"
    r"guarantee|tenure|service\s+agreement|lock-in|fixed[\s-]term|term\b|"
    r"of\s+(?:growth|operations?|excellence|service|existence|innovation|business|history|"
    r"trust|success|profitability|age|study|studies|college|education|schooling))\b",
    _I,
)
# Company history earlier in the sentence.
_COMPANY_BEFORE = re.compile(
    r"\b(?:founded|established|since|in\s+business|we\s+have|we've|we’ve|we\s+are|"
    r"track\s+record|trusted\s+by|legacy|celebrat\w*|our\s+company|the\s+company\s+has|"
    r"journey|existence|old\s+company|age)\b",
    _I,
)
_PREFERRED = re.compile(
    r"\b(?:preferred|preferably|preferable|nice[\s-]to[\s-]have|bonus|a\s+plus|plus\s+point|"
    r"ideally|desirable|desired|advantage|advantageous|good[\s-]to[\s-]have)\b",
    _I,
)
# Next to the years: the whole-career requirement ("6-10 years overall experience, minimum 2
# years in agentic AI" asks for 6, not 2).
_OVERALL = re.compile(r"\b(?:overall|total|in\s+total|cumulative|combined)\b", _I)
_SUB_REQUIREMENT = re.compile(
    r"\b(?:including|incl|of\s+which|out\s+of\s+which|within\s+which|among\s+which)\s*\W*$", _I
)


@dataclass(frozen=True)
class _Candidate:
    low: int
    high: int | None
    rank: int  # 0 overall, 1 plain, 2 sub-requirement, 3 preferred


def _number(raw: str) -> float:
    key = raw.casefold()
    return float(_NUMBER_WORDS[key]) if key in _NUMBER_WORDS else float(raw)


def _years(kind: str, numbers: list[float]) -> tuple[int, int | None] | None:
    if kind == "range":
        low, high = math.floor(numbers[0]), math.ceil(numbers[1])
        return (low, high) if high >= low else None
    if kind == "range_months":
        low, high = math.floor(numbers[0] / 12), math.ceil(numbers[1] / 12)
        return (low, high) if high >= low else None
    if kind == "months":
        return math.floor(numbers[0] / 12), None
    if kind == "up_to":
        return 0, math.ceil(numbers[0])
    return math.floor(numbers[0]), None


def _tied_to_experience(before: str, after: str) -> bool:
    head = _first_words(after, 8)
    return bool(
        _EXPERIENCE_AFTER.search(head)
        or _EXPERIENCE_BEFORE.search(_last_words(before, 7))
        or _IN_AS_ROLE.search(head)
    )


def _candidates(sentence: str, *, title: bool = False) -> list[_Candidate]:
    """Every numeric experience phrase of one sentence. In a title ("Java Developer (2-5
    Yrs)") years count without an experience word; "yoe" is one itself."""
    taken: list[tuple[int, int]] = []
    found: list[_Candidate] = []
    for kind, pattern in _EXPERIENCE_PATTERNS:
        for match in pattern.finditer(sentence):
            start, end = match.span()
            if any(start < e and s < end for s, e in taken):
                continue
            taken.append((start, end))
            before, after = sentence[:start], sentence[end:]
            if _NOT_EXPERIENCE_AFTER.search(_first_words(after, 4)):
                continue
            if _COMPANY_BEFORE.search(_last_words(before, 10)):
                continue
            implicit = title or "yoe" in match.group(0).casefold()
            if not implicit and not _tied_to_experience(before, after):
                continue
            numbers = [_number(g) for g in match.groups() if g is not None]
            years = _years(kind, numbers)
            if years is None:
                continue
            low, high = years
            if low > MAX_MIN_YEARS or (high is not None and high > MAX_MAX_YEARS):
                continue
            window = f"{_last_words(before, 12)} {_first_words(after, 12)}"
            if _PREFERRED.search(window):
                rank = 3
            elif _SUB_REQUIREMENT.search(_last_words(before, 4)):
                rank = 2
            elif _OVERALL.search(f"{_last_words(before, 4)} {_first_words(after, 3)}"):
                rank = 0
            else:
                rank = 1
            found.append(_Candidate(low, high, rank))
    return found


def _requirement(titles: Iterable[str], sentences: Iterable[str]) -> _Candidate | None:
    found = [
        *(c for s in titles for c in _candidates(s, title=True)),
        *(c for s in sentences for c in _candidates(s)),
    ]
    if not found:
        return None
    best_rank = min(c.rank for c in found)
    return min(
        (c for c in found if c.rank == best_rank),
        key=lambda c: (c.low, c.high if c.high is not None else MAX_MAX_YEARS + 1),
    )


# Zero markers.
_STRONG_TITLE = re.compile(
    r"\b(?:intern|interns|internship|internships|trainee|trainees|apprentice|apprenticeship|"
    r"fresher|freshers)\b",
    _I,
)
_FRESHER = re.compile(r"\bfreshers?\b", _I)
_NO_EXPERIENCE = re.compile(
    r"\b(?:no\s+(?:prior\s+|previous\s+|work\s+|professional\s+|industry\s+|formal\s+)?"
    r"experience\s+(?:is\s+)?(?:required|needed|necessary|expected)|"
    r"experience\s*(?:required|level)?\s*[:\-–]?\s*(?:not\s+required|not\s+mandatory|"
    r"not\s+necessary|none|nil)\b|zero\s+experience)",
    _I,
)
_WEAK_ZERO = re.compile(
    r"\b(?:new[\s-]?grad(?:uate)?s?|recent(?:ly)?\s+(?:college\s+|university\s+)?graduat\w*|"
    r"entry[\s-]?level|early[\s-]career|university\s+grad\w*|college\s+grad\w*|"
    r"campus\s+(?:hire|hires|hiring|recruit\w*|placement\w*|drive)|"
    r"graduate\s+(?:engineer\s+)?trainee|just\s+graduated|graduate\s+program\w*)\b",
    _I,
)
_WEAK_TITLE = re.compile(
    r"\b(?:new[\s-]?grad(?:uate)?s?|entry[\s-]?level|early[\s-]career|graduate|grad|"
    r"university|campus)\b",
    _I,
)
# Before a marker: a negation ("not for freshers", "non-fresher").
_NEGATED_BEFORE = re.compile(
    r"\b(?:no|not|non|except|excluding|nor)\b(?:\s+\S+){0,2}\s*-?\s*$", _I
)
_NEGATED_AFTER = re.compile(
    r"^(?:need\s+not|needn't|should\s+not|cannot|can't|can\s+not|are\s+not|will\s+not|"
    r"won't|not|please\s+do\s+not|do\s+not)\b",
    _I,
)
# Before a marker: it is about other people ("mentor new grads", "lead entry-level engineers").
_OTHERS_BEFORE = re.compile(
    r"\b(?:mentor\w*|guid\w*|coach\w*|manag\w*|lead|leading|leads|onboard\w*|supervis\w*|"
    r"teach\w*)\b(?:\s+\S+){0,3}\s*$",
    _I,
)


def _marker(pattern: re.Pattern[str], sentences: Iterable[str]) -> bool:
    for sentence in sentences:
        for match in pattern.finditer(sentence):
            before = _last_words(sentence[: match.start()], 5)
            after = _first_words(sentence[match.end() :], 4)
            if _NEGATED_BEFORE.search(before) or _NEGATED_AFTER.search(after):
                continue
            if _OTHERS_BEFORE.search(before):
                continue
            return True
    return False


_ENTRY_LABEL = re.compile(
    r"\b(?:intern|internship|entry|entry[\s_-]level|new[\s-]?grad|graduate|fresher)\b", _I
)


def seniority_is_entry(label: str) -> bool:
    """Whether a source's own level label says entry level or internship ("Entry level",
    "Internship", "entry_level", "Mid-level, Entry-level")."""
    return bool(_ENTRY_LABEL.search(label.replace("_", " ")))


def experience(
    title: str,
    description: str = "",
    *,
    seniority: str = "",
    job_type: str | None = None,
) -> tuple[int | None, int | None]:
    """``(min, max)`` years of experience the role asks for, or ``(None, None)``."""
    title_sentences = _sentences(title)
    description_sentences = _sentences(description)
    sentences = [*title_sentences, *description_sentences]
    numeric = _requirement(title_sentences, description_sentences)
    strong = (
        job_type == "internship"
        or _marker(_STRONG_TITLE, title_sentences)
        or _marker(_FRESHER, sentences)
        or bool(_NO_EXPERIENCE.search(description))
    )
    if strong:
        if numeric is not None and numeric.low == 0:
            return 0, numeric.high
        return 0, None
    if numeric is not None:
        return numeric.low, numeric.high
    if (
        _marker(_WEAK_ZERO, sentences)
        or _marker(_WEAK_TITLE, title_sentences)
        or seniority_is_entry(seniority)
    ):
        return 0, None
    return None, None


# --------------------------------------------------------------------------- batches

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_YEAR4 = r"20\d\d"
_ITEM = r"(?:" + _MONTH + r"\s*,?\s*)?(?:" + _YEAR4 + r"|'?\d\d)(?!\d)"
_SEP = r"\s*(?:/|,|&|\+|\band\b|\bor\b|-|–|—|\bto\b|\|)\s*"
_YEAR_LIST = (
    r"(?P<years>(?:" + _MONTH + r"\s*,?\s*)?" + _YEAR4 + r"(?!\d)(?:" + _SEP + _ITEM + r")*)"
)
_BATCH_WORDS_BEFORE = (
    r"(?:batch(?:es)?|class|pass[\s-]?outs?|passing\s+out|passed\s+out|graduat\w*|"
    r"year\s+of\s+(?:passing|graduation|pass[\s-]?out)|yop|passing\s+year|pass[\s-]?out\s+year)"
)
_BATCH_BEFORE = re.compile(
    r"\b" + _BATCH_WORDS_BEFORE + r"\s*(?:year|date)?\s*(?:of|in|:|-|–|between|from|is|by)?"
    r"\s*(?:of|in|:|between|from)?\s*" + _YEAR_LIST,
    _I,
)
_BATCH_AFTER = re.compile(
    _YEAR_LIST + r"\s*(?:batch(?:es)?|pass[\s-]?outs?|passing\s+out|graduates?|grads?|"
    r"graduating|graduation|passouts?)\b",
    _I,
)
_DEGREE = (
    r"(?:\b(?i:b\.?\s?tech|m\.?\s?tech|btech|mtech|b\.?\s?sc|m\.?\s?sc|b\.?\s?com|bca|mca|"
    r"bba|mba|b\.?\s?arch|diploma)\b|\bB\.E\b\.?|\bBE\b|\bM\.E\b\.?|\bME\b)"
)
_BATCH_DEGREE = re.compile(
    _DEGREE + r"(?:\s*/\s*" + _DEGREE + r")*\s*[(:\-–,]?\s*(?:graduates?\s*|students?\s*)?"
    r"(?i:batch\s*)?(?i:of\s*)?(?i:" + _YEAR_LIST + r")(?!\s*-\s*\d{2}\s*(?:years?|yrs?))",
)
# A year preceded by these is company history, not a batch.
_HISTORY_BEFORE = re.compile(
    r"\b(?:founded|since|established|copyright|fy|q[1-4]|in)\s*$|©\s*$", _I
)
_TOKEN = re.compile(r"20\d\d|'?\d\d(?!\d)|-|–|—|\bto\b|\bbetween\b", _I)
_RANGE_TOKENS = frozenset({"-", "–", "—", "to"})


def _years_of(text: str, between: bool) -> list[int]:
    years: list[int] = []
    range_next = False
    century = None
    for token in _TOKEN.findall(text):
        low = token.casefold()
        if low in _RANGE_TOKENS:
            range_next = bool(years)
            continue
        if low == "between":
            continue
        if len(token.lstrip("'")) == 4:
            year = int(token)
        elif century is not None:
            year = century + int(token.lstrip("'"))
        else:
            continue
        century = year - year % 100
        if range_next and years and 0 < year - years[-1] <= MAX_BATCHES:
            years.extend(range(years[-1] + 1, year + 1))
        else:
            years.append(year)
        range_next = False
    if between and len(years) == 2 and 0 < years[1] - years[0] <= MAX_BATCHES:
        years = list(range(years[0], years[1] + 1))
    return years


def batches(title: str, description: str = "") -> tuple[int, ...]:
    """The graduation batches the Listing is open to, sorted; empty when it does not say."""
    found: set[int] = set()
    for sentence in [*_sentences(title), *_sentences(description)]:
        for pattern in (_BATCH_BEFORE, _BATCH_AFTER, _BATCH_DEGREE):
            for match in pattern.finditer(sentence):
                if pattern is _BATCH_AFTER and _HISTORY_BEFORE.search(
                    sentence[: match.start()]
                ):
                    continue
                between = "between" in match.group(0).casefold()
                found.update(
                    y
                    for y in _years_of(match.group("years"), between)
                    if FIRST_BATCH <= y <= LAST_BATCH
                )
    if len(found) > MAX_BATCHES:
        return ()
    return tuple(sorted(found))


# --------------------------------------------------------------------------- entry points


def extract(
    title: str,
    description: str = "",
    *,
    seniority: str = "",
    job_type: str | None = None,
) -> Levels:
    """The Listing's experience range and eligible batches (see the module docstring)."""
    low, high = experience(title, description, seniority=seniority, job_type=job_type)
    return Levels(low, high, batches(title, description))


# English stems (Postgres ``english`` config) mapped back to a word the patterns read.
_STEMS = {
    "experi": "experience",
    "experienc": "experienced",
    "year": "years",
    "yr": "yrs",
    "month": "months",
    "fresher": "freshers",
    "graduat": "graduating",
    "entri": "entry",
    "least": "at least",
    "passout": "passouts",
    "requir": "required",
    "welcom": "welcome",
    "profession": "professional",
    "industri": "industry",
    "relev": "relevant",
    "prefer": "preferred",
    "minimum": "minimum",
    "intern": "intern",
    "apprentic": "apprentice",
    "establish": "established",
    "found": "founded",
    "batch": "batch",
    "januari": "january",
    "februari": "february",
    "juli": "july",
    "septemb": "september",
    "octob": "october",
    "novemb": "november",
    "decemb": "december",
}
_SMALL_NUMBER = re.compile(r"\d{1,2}")
_YEAR_NUMBER = re.compile(r"20\d\d")
_MONTH_WORDS = frozenset(
    {"january", "february", "march", "april", "may", "june", "july", "august", "september",
     "october", "november", "december"}
)


def lexeme_text(positioned: Iterable[tuple[int, str]]) -> str:
    """An approximate word stream from ``(position, lexeme)`` pairs of a ``search_doc``.
    Stop words are gone, so a gap between two small numbers reads "to" ("0 to 2" was "0
    _ 2") and between two years "and"; a "-2" lexeme after a number rejoins it ("0-2"), and
    two adjacent rising small numbers ("3 4", from "3–4") read as a range too. Month stems
    are spelled out so batch dates ("graduating December 2027") still read."""
    words: list[str] = []
    last_pos: int | None = None
    last_word = ""
    for pos, lexeme in sorted(positioned):
        word = _STEMS.get(lexeme, lexeme)
        if lexeme.startswith("-") and lexeme[1:].isdigit() and last_pos == pos - 1:
            words[-1] = f"{words[-1]}-{lexeme[1:]}"
            last_pos, last_word = pos, lexeme[1:]
            continue
        small_pair = bool(_SMALL_NUMBER.fullmatch(last_word) and _SMALL_NUMBER.fullmatch(lexeme))
        if (
            small_pair
            and last_pos == pos - 1
            and int(last_word) < int(lexeme)
        ):
            # "3–4 years" (an en dash is dropped, not kept as "-4") reads "3 4 years".
            words.append("to")
        elif _YEAR_NUMBER.fullmatch(last_word) and word in _MONTH_WORDS:
            # "graduating December 2027 – June 2029": the dash or "and" is gone; a range
            # keeps every year in between (never hides a Student it should show).
            words.append("to")
        elif last_pos is not None and pos - last_pos > 1:
            if small_pair:
                words.append("to")
            elif _YEAR_NUMBER.fullmatch(last_word) and _YEAR_NUMBER.fullmatch(lexeme):
                words.append("and")
        words.append(word)
        last_pos, last_word = pos, lexeme
    return " ".join(words)


def extract_from_lexemes(
    title: str,
    lexemes: str,
    *,
    job_type: str | None = None,
) -> Levels:
    """:func:`extract` for a Listing whose description survives only as ``search_doc``
    lexemes (:func:`lexeme_text`). No punctuation survives, so there are no sentence
    boundaries; the word windows still bound every match."""
    return extract(title, lexemes, job_type=job_type)


__all__ = [
    "UNKNOWN",
    "Levels",
    "batches",
    "experience",
    "extract",
    "extract_from_lexemes",
    "lexeme_text",
    "seniority_is_entry",
]
