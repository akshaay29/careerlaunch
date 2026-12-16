"""Experience level and graduation batch of a Listing (spec-experience-and-batch-filter).

:func:`extract` reads the title, the description and the source's own seniority label once,
at ingest, and returns :class:`Levels`: the minimum and maximum years of experience the
role asks for and the graduation batches it is open to. Only those numbers are stored; the
description never is (AD-7). Pure and deterministic: regular expressions only, no I/O.

Every text is first normalised: each run of whitespace (tabs and no-break spaces included)
becomes one space and line breaks become sentence breaks, so no pattern ever sees two
spaces in a row. The patterns give each optional token its own leading space, and look-back
windows are fixed-size character slices, so matching is linear in the text's length.

Experience
    A numeric phrase ("0-2 years", "2+ yrs", "3yrs", "at least 3 years", "up to 2 years",
    "2 years 6 months", "6 months - 2 years", "6 months") counts only when it is tied to
    experience: an experience word just after it ("3 years of professional experience") or
    just before it ("Experience: 2-4 yrs"), or "years in/as" a role or field ("2+ years in
    software development"). Company history ("founded 10 years ago", "a 2-year contract",
    "we have 12 years of experience"), a degree's length ("B.Tech (4 years)"), a technology
    version ("Java 8 years") and a minimum over 15 never count. A months-only phrase never
    undercuts a phrase in years. When several phrases count, an "overall" / "total" one wins,
    then the smallest minimum among the plain ones, then among sub-requirements ("including
    2+ years with Kubernetes"), then among preferred ones ("3 years is a plus").

    Zero markers. Strong ones (an intern / trainee / apprentice / fresher title where that
    is the role itself, an internship job type, a positive "fresher(s)", "no experience
    required") set the minimum to 0 only when no number counted or the stated minimum is at
    most 1 (its maximum is kept: "Freshers can apply. 1-3 years" is (0, 3)); a larger stated
    minimum wins ("we hire freshers too, but this role needs 5 years" is 5). Weak ones
    ("entry level", "new grad", "recent graduate", the source's "Entry level" / "Internship"
    label) apply only when no number counted. A negated marker ("not for freshers") or one
    about other people ("mentor new grads") never counts.

Batches
    Years 2015-2035 tied to a batch, passing-out, graduation or degree word: "2025 batch",
    "2024/2025/2026 batch", "2025-26 batch", "batch of 2026", "class of 2026", "graduating
    in 2026", "2025 passouts", "B.Tech 2025", "YOP 2025". Ranges expand ("2024-2026"). An
    open-ended phrase ("2020 onwards", "2024 or later", "graduating by 2026") or a range
    wider than :data:`MAX_BATCHES` years gives no batches at all (unknown), never a guess.

:func:`extract_from_lexemes` reads a Listing stored before this module existed: its
``search_doc`` keeps the description's English stems with their positions, and
:func:`lexeme_text` rebuilds an approximate word stream from them. Stop words (so every
negation) and punctuation are gone there, so that mode reads numbers only: no description
markers, no batches, and the largest stated minimum (erring towards "not a fresher role").
"""

import math
import re
from collections.abc import Iterable
from itertools import islice
from dataclasses import dataclass

# A required minimum above this is not a student-relevant requirement (or not one at all).
MAX_MIN_YEARS = 15
MAX_MAX_YEARS = 20
FIRST_BATCH = 2015
LAST_BATCH = 2035
MAX_BATCHES = 10

# How far (in characters) a phrase looks back or ahead for its context.
_WINDOW = 200
# Phrases read per sentence (a real posting states a handful; this bounds a hostile one).
_MAX_PHRASES = 50
# Characters of a text read at all.
_MAX_TEXT = 100_000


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

_HSPACE = re.compile(r"[^\S\n]+")
_LINE_BREAKS = re.compile(r" ?\n[ \n]*")
# Abbreviations whose dot is not a sentence end ("min. 2 yrs", "e.g. 2 years").
_ABBREVIATIONS = re.compile(
    r"\b(min|max|exp|yrs?|approx|incl|e\.g|i\.e|no|vs|etc|sr|jr|b\.e|m\.e|b\.tech|m\.tech|"
    r"b\.sc|m\.sc|b\.com|b\.arch)\.",
    _I,
)
_SENTENCE_END = re.compile(r"[.!?;](?= |\n|$)|\n|[•▪●◦■□►]| \| ")
_WORD = re.compile(r"[\w+#'’.-]+")


def normalise(text: str) -> str:
    """Every whitespace run as one space, line breaks as one ``\\n``."""
    return _LINE_BREAKS.sub("\n", _HSPACE.sub(" ", text)).strip()


def _sentences(text: str) -> list[str]:
    # Requirements sit near the top; a longer text is cut (a bound on the work, not a limit
    # any real posting reaches).
    text = text[:_MAX_TEXT]
    text = _ABBREVIATIONS.sub(lambda m: m.group(1).replace(".", ""), normalise(text))
    return [s.strip() for s in _SENTENCE_END.split(text) if s and s.strip()]


def _last_words(text: str, n: int) -> str:
    return " ".join(_WORD.findall(text[-_WINDOW:])[-n:])


def _first_words(text: str, n: int) -> str:
    return " ".join(_WORD.findall(text[:_WINDOW])[:n])


# --------------------------------------------------------------------------- experience

_NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10,
}
# A number on its own: not part of a longer number or a version ("3.12.1"), not inside a
# word; a unit may follow at once ("3yrs").
_NUM = (
    r"(?<![\w.])(\d{1,2}(?:\.\d{1,2})?(?!\d|\.\d)|(?:"
    + "|".join(_NUMBER_WORDS)
    + r")\b)"
)
_UNIT = r"(?:years?|yrs?|yr\(s\)|year\(s\)|yoe)\b"
_MONTHS = r"(?:months?|mos?)\b"
_GAP = r"(?: ?- ?| )?"
_PLUS = r"(?: ?\+)?"
_TO = r"(?: ?(?:-|–|—|~) ?| to )"

# (kind, pattern). Earlier kinds win an overlap.
_EXPERIENCE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "years_months",
        re.compile(
            _NUM + r" ?(?:years?|yrs?|y(?=\d))(?: and | ?, ?| ?& ?| )?"
            r"(\d{1,2})(?!\d) ?(?:months?|mos?|m)\b",
            _I,
        ),
    ),
    ("range", re.compile(_NUM + _TO + _NUM + _PLUS + _GAP + _UNIT, _I)),
    ("range_mixed", re.compile(_NUM + _GAP + _MONTHS + _TO + _NUM + _PLUS + _GAP + _UNIT, _I)),
    ("range_months", re.compile(_NUM + _TO + _NUM + _GAP + _MONTHS, _I)),
    (
        "at_least",
        re.compile(
            r"\b(?:at ?least|minimum(?: of)?|min|more than|over|greater than|no less than|"
            r"not less than) ?" + _NUM + _PLUS + _GAP + _UNIT,
            _I,
        ),
    ),
    (
        "up_to",
        re.compile(
            r"\b(?:up ?to|less than|under|maximum(?: of)?|max|not more than|no more than|"
            r"below) ?" + _NUM + _GAP + _UNIT,
            _I,
        ),
    ),
    (
        "plus",
        re.compile(
            _NUM + r"(?: ?\+| plus)" + _GAP + _UNIT + r"|" + _NUM + _GAP + _UNIT
            + r"(?: ?\+| or more| or above| and above| plus\b| or greater)",
            _I,
        ),
    ),
    ("single", re.compile(_NUM + _GAP + _UNIT, _I)),
    ("months", re.compile(_NUM + _PLUS + _GAP + _MONTHS, _I)),
)
_MONTHS_KINDS = frozenset({"range_months", "months"})

_EXPERIENCE_AFTER = re.compile(
    r"^(?:of |in )?(?:[\w/+#.’'-]+ ){0,5}?(?:experience|exp|expertise|yoe|professional|"
    r"industry|industrial|hands-on|hands|relevant|work history|working experience|"
    r"post-qualification|post qualification)\b",
    _I,
)
_EXPERIENCE_BEFORE = re.compile(r"\b(?:experience|exp|experienced|yoe)\b(?: \S+){0,5}$", _I)
_IN_AS_ROLE = re.compile(
    r"^(?:in|as|within|on) (?:an? |the )?(?:[\w/+#.’'-]+ ){0,3}?"
    r"(?:roles?|positions?|development|developer|engineering|engineer|programming|software|"
    r"coding|field|domain|industry|similar|related|relevant|tech|technology|it|backend|"
    r"frontend|full ?-?stack|data|devops|cloud|testing|qa|analytics|ml|ai|product|"
    r"startups?|companies|company|teams?|web|mobile|android|ios|security|sde|swe)\b",
    _I,
)
# Words right after the years that make them something other than experience.
_NOT_EXPERIENCE_AFTER = re.compile(
    r"^(?:\(s\) )?(?:old|ago|contract|bond|agreement|commitment|warranty|programs?|"
    r"programmes?|degrees?|course|courses|plan|roadmap|anniversary|history|journey|"
    r"guarantee|tenure|service agreement|lock-in|fixed ?-?term|term\b|"
    r"of (?:growth|operations?|excellence|service|existence|innovation|business|history|"
    r"trust|success|profitability|age|study|studies|college|education|schooling))\b",
    _I,
)
# Company history earlier in the sentence.
_COMPANY_BEFORE = re.compile(
    r"\b(?:founded|established|since|in business|we have|we've|we’ve|we are|"
    r"track record|trusted by|legacy|celebrat\w*|our company|the company has|"
    r"journey|existence|old company|age)\b",
    _I,
)
# Right before the number: a degree (its length, "B.Tech (4 years)") or a technology whose
# versions are small numbers ("Java 8 years", "Python 3").
_DEGREE_BEFORE = re.compile(
    r"(?:\b(?i:b\.? ?tech|m\.? ?tech|btech|mtech|b\.? ?sc|m\.? ?sc|bca|mca|bba|mba|diploma|"
    r"degree|bachelor'?s?|master'?s?|phd|course|programme|program)|\b(?:BE|ME|B\.E|M\.E))"
    r"\.? ?[(:–-]? ?$"
)
_TECH_BEFORE = re.compile(
    r"(?<![\w.])(?:java|jdk|python|angular|php|ios|android|\.net|asp\.net|c\+\+|c#|"
    r"node(?:\.?js)?|vue|swift|spring|html|css|es|ecmascript|version|ver|v)\.? ?$",
    _I,
)
_PREFERRED = re.compile(
    r"\b(?:preferred|preferably|preferable|nice ?-?to ?-?have|bonus|a plus|plus point|"
    r"ideally|desirable|desired|advantage|advantageous|good ?-?to ?-?have)\b",
    _I,
)
# Next to the years: the whole-career requirement ("6-10 years overall experience, minimum 2
# years in agentic AI" asks for 6, not 2).
_OVERALL = re.compile(r"\b(?:overall|total|in total|cumulative|combined)\b", _I)
_SUB_REQUIREMENT = re.compile(
    r"\b(?:including|incl|of which|out of which|within which|among which) ?\W*$", _I
)
_CLAUSE_BREAK = re.compile(r"[,;]")


@dataclass(frozen=True)
class _Candidate:
    low: int
    high: int | None
    rank: int  # 0 overall, 1 plain, 2 sub-requirement, 3 preferred
    months: bool  # a months-only phrase


def _number(raw: str) -> float:
    key = raw.casefold()
    return float(_NUMBER_WORDS[key]) if key in _NUMBER_WORDS else float(raw)


def _years(kind: str, numbers: list[float]) -> tuple[int, int | None] | None:
    if kind == "range":
        low, high = math.floor(numbers[0]), math.ceil(numbers[1])
        return (low, high) if high >= low else None
    if kind == "range_mixed":
        low, high = math.floor(numbers[0] / 12), math.ceil(numbers[1])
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


def _clause_tail(text: str) -> str:
    """``text`` after its last comma or semicolon (the clause a phrase sits in)."""
    breaks = [m.end() for m in _CLAUSE_BREAK.finditer(text)]
    return text[breaks[-1] :] if breaks else text


def _clause_head(text: str) -> str:
    found = _CLAUSE_BREAK.search(text)
    return text[: found.start()] if found else text


def _matches(sentence: str) -> list[tuple[int, int, str, re.Match[str]]]:
    """Every numeric phrase of a sentence, in order; an earlier kind wins an overlap."""
    taken: list[tuple[int, int, str, re.Match[str]]] = []
    used = bytearray(len(sentence))  # linear overlap test: phrases are short
    for kind, pattern in _EXPERIENCE_PATTERNS:
        for match in islice(pattern.finditer(sentence), _MAX_PHRASES * 4):
            start, end = match.span()
            if any(used[start:end]):
                continue
            used[start:end] = b"\x01" * (end - start)
            taken.append((start, end, kind, match))
    return sorted(taken, key=lambda t: t[0])


def _candidates(sentence: str, *, title: bool = False) -> list[_Candidate]:
    """Every numeric experience phrase of one sentence. In a title ("Java Developer (2-5
    Yrs)") years count without an experience word; "yoe" is one itself."""
    found: list[_Candidate] = []
    previous_end = 0
    for start, end, kind, match in _matches(sentence)[:_MAX_PHRASES]:
        before = sentence[max(0, start - _WINDOW) : start]
        after = sentence[end : end + _WINDOW]
        own_before = sentence[max(previous_end, start - _WINDOW) : start]
        previous_end = end
        if _NOT_EXPERIENCE_AFTER.search(_first_words(after, 4)):
            continue
        if _COMPANY_BEFORE.search(_last_words(before, 10)):
            continue
        if _DEGREE_BEFORE.search(before[-40:]) or _TECH_BEFORE.search(before[-20:]):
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
        elif _OVERALL.search(
            f"{_last_words(_clause_tail(own_before), 4)} "
            f"{_first_words(_clause_head(after), 3)}"
        ):
            rank = 0
        else:
            rank = 1
        found.append(_Candidate(low, high, rank, kind in _MONTHS_KINDS))
    return found


def _requirement(
    titles: Iterable[str], sentences: Iterable[str], *, lexemes: bool = False
) -> _Candidate | None:
    found = [
        *(c for s in titles for c in _candidates(s, title=True)),
        *(c for s in sentences for c in _candidates(s)),
    ]
    # A months-only phrase ("6 months of internship experience") never undercuts years.
    if any(not c.months for c in found):
        found = [c for c in found if not c.months]
    if not found:
        return None
    if lexemes:
        # No punctuation or stop words: "preferred" and "including" leak across phrases,
        # so the largest stated minimum is the safe reading.
        return max(found, key=lambda c: (c.low, c.high if c.high is not None else -1))
    best_rank = min(c.rank for c in found)
    return min(
        (c for c in found if c.rank == best_rank),
        key=lambda c: (c.low, c.high if c.high is not None else MAX_MAX_YEARS + 1),
    )


# Zero markers.
_STRONG_TITLE = re.compile(
    r"\b(?:intern|interns|internship|internships|trainee|trainees|apprentice|apprenticeship|"
    r"apprentices|fresher|freshers)\b",
    _I,
)
# After a title marker in the same part of the title: the role is someone who runs the
# programme ("Internship Program Manager", "Intern Recruiter"), not the intern.
_TITLE_SEGMENT_END = re.compile(r" ?[-–—|,(/:] ?")
_STAFF_WORD = re.compile(
    r"\b(?:programs?|programmes?|coordinators?|managers?|management|recruiters?|recruiting|"
    r"recruitment|lead|leads|director|head|specialists?|partner|mentors?|administrators?|"
    r"operations|officer|advisor|hiring|acquisition)\b",
    _I,
)
_FRESHER = re.compile(r"\bfreshers?\b", _I)
_NO_EXPERIENCE = re.compile(
    r"\b(?:no (?:prior |previous |work |professional |industry |formal )?"
    r"experience (?:is )?(?:required|needed|necessary|expected)|"
    r"experience(?: required| level)? ?[:\-–]? ?(?:not required|not mandatory|"
    r"not necessary|none|nil)\b|zero experience)",
    _I,
)
_WEAK_ZERO = re.compile(
    r"\b(?:new ?-?grad(?:uate)?s?|recent(?:ly)? (?:college |university )?graduat\w*|"
    r"entry ?-?level|early ?-?careers?|university grad\w*|college grad\w*|"
    r"campus (?:hire|hires|hiring|recruit\w*|placement\w*|drive)|"
    r"graduate (?:engineer )?trainee|just graduated|graduate program\w*|"
    r"leadership development program\w*)\b",
    _I,
)
_WEAK_TITLE = re.compile(
    r"\b(?:new ?-?grad(?:uate)?s?|entry ?-?level|early ?-?careers?|graduate|grad|"
    r"university|campus|leadership development program\w*|ldp)\b",
    _I,
)
# Before a marker: a negation ("not for freshers", "non-fresher").
_NEGATED_BEFORE = re.compile(r"\b(?:no|not|non|except|excluding|nor)\b(?: \S+){0,2} ?-?$", _I)
_NEGATED_AFTER = re.compile(
    r"^(?:need not|needn't|should not|cannot|can't|can not|are not|will not|"
    r"won't|not|please do not|do not)\b",
    _I,
)
# Before a marker: it is about other people ("mentor new grads", "lead entry-level engineers").
_OTHERS_BEFORE = re.compile(
    r"\b(?:mentor\w*|guid\w*|coach\w*|manag\w*|lead|leading|leads|onboard\w*|supervis\w*|"
    r"teach\w*)\b(?: \S+){0,3}$",
    _I,
)


def _marker(pattern: re.Pattern[str], sentences: Iterable[str]) -> bool:
    for sentence in sentences:
        for match in islice(pattern.finditer(sentence), _MAX_PHRASES):
            before = _last_words(sentence[max(0, match.start() - _WINDOW) : match.start()], 5)
            after = _first_words(sentence[match.end() : match.end() + _WINDOW], 4)
            if _NEGATED_BEFORE.search(before) or _NEGATED_AFTER.search(after):
                continue
            if _OTHERS_BEFORE.search(before):
                continue
            return True
    return False


def _title_role_marker(
    titles: Iterable[str], pattern: re.Pattern[str] = _STRONG_TITLE
) -> bool:
    """An intern / trainee / apprentice / fresher title (or a ``pattern`` term) where that is
    the role itself."""
    for title in titles:
        for match in pattern.finditer(title):
            rest = title[match.end() : match.end() + _WINDOW]
            boundary = _TITLE_SEGMENT_END.search(rest)
            segment = rest[: boundary.start()] if boundary else rest
            head = title[max(0, match.start() - _WINDOW) : match.start()]
            cut = list(_TITLE_SEGMENT_END.finditer(head))
            lead = head[cut[-1].end() :] if cut else head
            if _STAFF_WORD.search(segment) or re.search(r"\b(?:head|director) of\b", lead, _I):
                continue
            if _NEGATED_BEFORE.search(_last_words(lead, 3)):
                continue
            return True
    return False


_ENTRY_LABEL = re.compile(
    r"\b(?:intern|internship|entry|entry ?-?level|new ?-?grad|graduate|fresher|"
    r"early ?-?careers?|leadership development)\b",
    _I,
)


def seniority_is_entry(label: str) -> bool:
    """Whether a source's own level label says entry level or internship ("Entry level",
    "Internship", "entry_level", "Mid-level, Entry-level")."""
    return bool(_ENTRY_LABEL.search(normalise(label.replace("_", " "))))


def experience(
    title: str,
    description: str = "",
    *,
    seniority: str = "",
    job_type: str | None = None,
    lexemes: bool = False,
) -> tuple[int | None, int | None]:
    """``(min, max)`` years of experience the role asks for, or ``(None, None)``. With
    ``lexemes`` the description is a :func:`lexeme_text` stream: numbers only."""
    return _experience(
        _sentences(title),
        _sentences(description),
        seniority=seniority,
        job_type=job_type,
        lexemes=lexemes,
    )


def _experience(
    title_sentences: list[str],
    description_sentences: list[str],
    *,
    seniority: str,
    job_type: str | None,
    lexemes: bool,
) -> tuple[int | None, int | None]:
    numeric = _requirement(title_sentences, description_sentences, lexemes=lexemes)
    strong = job_type == "internship" or _title_role_marker(title_sentences)
    if not strong and not lexemes:
        strong = _marker(_FRESHER, description_sentences) or any(
            _NO_EXPERIENCE.search(s) for s in description_sentences
        )
    if strong and (numeric is None or numeric.low <= 1):
        return 0, numeric.high if numeric is not None else None
    if numeric is not None:
        return numeric.low, numeric.high
    weak = _marker(_WEAK_TITLE, title_sentences) or seniority_is_entry(seniority)
    if not weak and not lexemes:
        weak = _marker(_WEAK_ZERO, description_sentences)
    return (0, None) if weak else (None, None)


# --------------------------------------------------------------------------- batches

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_YEAR4 = r"20\d\d"
_ITEM = r"(?:" + _MONTH + r",? ?)?(?:" + _YEAR4 + r"|'?\d\d)(?!\d)"
_SEP = r"(?: ?(?:/|,|&|\+|-|–|—|\|) ?| (?:and|or|to) )"
_YEAR_LIST = (
    # At most 12 items: a longer list is never a batch list, and the bound keeps a scan that
    # starts at every year of a huge list linear.
    r"(?P<years>(?:" + _MONTH + r",? ?)?" + _YEAR4 + r"(?!\d)(?:" + _SEP + _ITEM + r"){0,11})"
)
_BATCH_WORDS_BEFORE = (
    r"(?:batch(?:es)?|class|pass ?-?outs?|passing out|passed out|"
    r"graduat(?:e|es|ing|ion)|"
    r"year of (?:passing|graduation|pass ?-?out)|yop|passing year|pass ?-?out year)"
)
_BATCH_BEFORE = re.compile(
    r"\b" + _BATCH_WORDS_BEFORE + r"(?: (?:year|date))?(?: ?[:–-]| (?:of|in|is|by|between|from))?"
    r"(?: (?:of|in|between|from))? ?" + _YEAR_LIST,
    _I,
)
_BATCH_AFTER = re.compile(
    _YEAR_LIST + r" ?(?:batch(?:es)?|pass ?-?outs?|passing out|graduates?|grads?|"
    r"graduating|graduation)\b",
    _I,
)
_DEGREE = (
    r"(?:\b(?i:b\.? ?tech|m\.? ?tech|btech|mtech|b\.? ?sc|m\.? ?sc|b\.? ?com|bca|mca|"
    r"bba|mba|b\.? ?arch|diploma)\b|\bB\.E\b\.?|\bBE\b|\bM\.E\b\.?|\bME\b)"
)
_BATCH_DEGREE = re.compile(
    _DEGREE + r"(?: ?/ ?" + _DEGREE + r"){0,5} ?[(:\-–,]? ?(?i:(?:graduates?|students?) )?"
    r"(?i:batch )?(?i:of )?(?i:" + _YEAR_LIST + r")(?! ?- ?\d{1,2} ?(?i:years?|yrs?))",
)
# A year preceded by these is company history, not a batch.
_HISTORY_BEFORE = re.compile(
    r"\b(?:founded|since|established|copyright|fy|q[1-4]|in) ?$|© ?$", _I
)
# Open-ended: the batches are not a closed list ("2020 onwards", "graduating by 2026").
_OPEN_AFTER = re.compile(
    r"^ ?(?:\+|onwards?|or (?:later|after|above|earlier|before|below)|"
    r"and (?:later|after|above|earlier|before|below)|& (?:above|later)|later)\b",
    _I,
)
_OPEN_CONNECTOR = re.compile(r"\b(?:by|before|after|until|till|prior to)\b", _I)
_TOKEN = re.compile(r"20\d\d|'?\d\d(?!\d)|-|–|—|\bto\b|\bbetween\b", _I)
_RANGE_TOKENS = frozenset({"-", "–", "—", "to"})


class _OpenEnded(Exception):
    """A batch phrase that is not a closed list of years."""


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
        if range_next and years and year > years[-1]:
            if year - years[-1] >= MAX_BATCHES:
                raise _OpenEnded
            years.extend(range(years[-1] + 1, year + 1))
        else:
            years.append(year)
        range_next = False
    if between and len(years) == 2 and years[1] > years[0]:
        if years[1] - years[0] >= MAX_BATCHES:
            raise _OpenEnded
        years = list(range(years[0], years[1] + 1))
    return years


def batches(title: str, description: str = "") -> tuple[int, ...]:
    """The graduation batches the Listing is open to, sorted; empty when it does not say
    (or says something open-ended)."""
    return _batches([*_sentences(title), *_sentences(description)])


def _batches(sentences: list[str]) -> tuple[int, ...]:
    found: set[int] = set()
    try:
        for sentence in sentences:
            for pattern in (_BATCH_BEFORE, _BATCH_AFTER, _BATCH_DEGREE):
                for match in islice(pattern.finditer(sentence), _MAX_PHRASES):
                    head =sentence[max(0, match.start() - _WINDOW) : match.start()]
                    if pattern is _BATCH_AFTER and _HISTORY_BEFORE.search(head[-20:]):
                        continue
                    lead = match.group(0)[: match.start("years") - match.start()]
                    tail = sentence[match.end("years") : match.end("years") + _WINDOW]
                    rest = sentence[match.end() : match.end() + _WINDOW]
                    if (
                        _OPEN_AFTER.search(tail)
                        or _OPEN_AFTER.search(rest)
                        or _OPEN_CONNECTOR.search(lead)
                    ):
                        raise _OpenEnded
                    years = match.group("years")
                    if re.search(r"\bfrom\b", lead, _I) and not re.search(
                        r"-|–|—|\bto\b|\band\b", years, _I
                    ):
                        raise _OpenEnded
                    between = "between" in match.group(0).casefold()
                    found.update(
                        y for y in _years_of(years, between) if FIRST_BATCH <= y <= LAST_BATCH
                    )
    except _OpenEnded:
        return ()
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
    title_sentences = _sentences(title)
    description_sentences = _sentences(description)
    low, high = _experience(
        title_sentences,
        description_sentences,
        seniority=seniority,
        job_type=job_type,
        lexemes=False,
    )
    return Levels(low, high, _batches([*title_sentences, *description_sentences]))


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
    "includ": "including",
    "ideal": "ideally",
    "desir": "desirable",
    "advantag": "advantage",
    "overal": "overall",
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
    are spelled out ("graduating December 2027")."""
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
        if small_pair and last_pos == pos - 1 and int(last_word) < int(lexeme):
            # "3–4 years" (an en dash is dropped, not kept as "-4") reads "3 4 years".
            words.append("to")
        elif _YEAR_NUMBER.fullmatch(last_word) and word in _MONTH_WORDS:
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
    lexemes (:func:`lexeme_text`). Negations, punctuation and stop words are gone, so only
    the numbers count (the largest stated minimum), plus the title and the job type; no
    batches are read (unknown until the Listing is collected again with its full text)."""
    low, high = experience(title, lexemes, job_type=job_type, lexemes=True)
    return Levels(low, high, ())


def title_names_role(title: str, pattern: re.Pattern[str]) -> bool:
    """Whether a ``pattern`` term in ``title`` is the role itself, not someone who runs it
    ("Software Engineer Intern" yes; "Intern Recruiter", "Head of Interns", "Internship
    Program Manager", "non-intern" no). Shared with ``listings.jobtype`` (spec-feed-quality)."""
    return _title_role_marker([normalise(title)[:_MAX_TEXT]], pattern)


__all__ = [
    "UNKNOWN",
    "Levels",
    "batches",
    "experience",
    "extract",
    "extract_from_lexemes",
    "lexeme_text",
    "normalise",
    "seniority_is_entry",
    "title_names_role",
]
