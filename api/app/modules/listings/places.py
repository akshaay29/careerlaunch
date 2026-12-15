"""Indian place names, shared by the relevance filter and the cross-source fingerprint
(spec-multi-source-collection), so both read a location the same way.

``INDIA_CITIES`` maps every spelling to one canonical city name (``bangalore`` and
``bengaluru`` are the same bucket); ``INDIA_STATES`` and ``INDIA_OTHER`` only say "India".
All names are lower-case; matching is case-insensitive and word-bounded.
"""

import re

INDIA_CITIES: dict[str, str] = {
    "bengaluru": "bengaluru",
    "bangalore": "bengaluru",
    "mumbai": "mumbai",
    "bombay": "mumbai",
    "navi mumbai": "mumbai",
    "thane": "mumbai",
    "pune": "pune",
    "hyderabad": "hyderabad",
    "secunderabad": "hyderabad",
    "chennai": "chennai",
    "madras": "chennai",
    "delhi": "delhi",
    "new delhi": "delhi",
    "ncr": "delhi",
    "delhi ncr": "delhi",
    "gurgaon": "gurugram",
    "gurugram": "gurugram",
    "noida": "noida",
    "greater noida": "noida",
    "kolkata": "kolkata",
    "calcutta": "kolkata",
    "ahmedabad": "ahmedabad",
    "gandhinagar": "gandhinagar",
    "gift city": "gandhinagar",
    "jaipur": "jaipur",
    "kochi": "kochi",
    "cochin": "kochi",
    "coimbatore": "coimbatore",
    "chandigarh": "chandigarh",
    "mohali": "chandigarh",
    "indore": "indore",
    "bhopal": "bhopal",
    "thiruvananthapuram": "thiruvananthapuram",
    "trivandrum": "thiruvananthapuram",
    "mysuru": "mysuru",
    "mysore": "mysuru",
    "mangaluru": "mangaluru",
    "mangalore": "mangaluru",
    "nagpur": "nagpur",
    "visakhapatnam": "visakhapatnam",
    "vizag": "visakhapatnam",
    "bhubaneswar": "bhubaneswar",
    "lucknow": "lucknow",
    "surat": "surat",
    "vadodara": "vadodara",
    "baroda": "vadodara",
    "puducherry": "puducherry",
    "pondicherry": "puducherry",
}
# Spellings that name a separate town folded into a metro's bucket (spec-feed-quality): a
# search for the metro includes them, a search for one of them matches only itself ("Thane"
# never returns all of Mumbai).
SATELLITES: frozenset[str] = frozenset({"thane", "navi mumbai", "mohali", "gift city"})
INDIA_STATES: tuple[str, ...] = (
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa", "gujarat",
    "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala", "madhya pradesh",
    "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland", "odisha", "orissa",
    "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura", "uttar pradesh",
    "uttarakhand", "west bengal", "jammu", "kashmir",
)
INDIA_OTHER: tuple[str, ...] = ("india", "bharat")
INDIA_PLACES: tuple[str, ...] = (*INDIA_OTHER, *INDIA_CITIES, *INDIA_STATES)


def word_pattern(words: tuple[str, ...] | list[str]) -> re.Pattern[str]:
    """Case-insensitive, word-bounded alternation, longest first ("new delhi" before
    "delhi")."""
    alternatives = sorted((re.escape(w) for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w.])(" + "|".join(alternatives) + r")(?![\w])", re.IGNORECASE)


INDIA = word_pattern(INDIA_PLACES)
_CITY = word_pattern(tuple(INDIA_CITIES))


def is_india(text: str) -> bool:
    return bool(INDIA.search(text))


def india_city(text: str) -> str | None:
    """The canonical name of the first Indian city in ``text``, or None."""
    match = _CITY.search(text)
    return INDIA_CITIES[_spelling(match.group(0))] if match else None


def _spelling(found: str) -> str:
    return " ".join(found.casefold().split())


# Every spelling of each canonical city, longest first.
_SPELLINGS: dict[str, tuple[str, ...]] = {}
for _name, _city in INDIA_CITIES.items():
    _SPELLINGS[_city] = (*_SPELLINGS.get(_city, ()), _name)
_SPELLINGS = {
    city: tuple(sorted(names, key=lambda n: (-len(n), n))) for city, names in _SPELLINGS.items()
}
# A city spelling inside free text: word-bounded, any run of whitespace between its words.
_CITY_LOOSE = re.compile(
    r"(?<![\w.])("
    + "|".join(
        r"\s+".join(re.escape(w) for w in name.split())
        for name in sorted(INDIA_CITIES, key=len, reverse=True)
    )
    + r")(?![\w])",
    re.IGNORECASE,
)


def city_aliases(term: str) -> tuple[str, ...]:
    """The spellings a location ``term`` should also match (spec-feed-quality): for each
    Indian city it names (word-bounded), every spelling of that city ("bengaluru" ->
    bangalore, bengaluru), or only itself for a :data:`SATELLITES` spelling. Lower-case,
    de-duplicated, longest first; empty when the term names no Indian city."""
    found: set[str] = set()
    for match in _CITY_LOOSE.finditer(term):
        spelling = _spelling(match.group(0))
        if spelling in SATELLITES:
            found.add(spelling)
        else:
            found.update(_SPELLINGS[INDIA_CITIES[spelling]])
    return tuple(sorted(found, key=lambda n: (-len(n), n)))


def alias_regex(aliases: tuple[str, ...] | list[str]) -> re.Pattern[str]:
    """A case-insensitive, word-bounded Python pattern for ``aliases`` (the twin of
    :func:`alias_sql_regex`)."""
    body = "|".join(r"\s+".join(re.escape(w) for w in a.split()) for a in aliases)
    return re.compile(rf"(?<!\w)(?:{body})(?!\w)", re.IGNORECASE)


def alias_sql_regex(aliases: tuple[str, ...] | list[str]) -> str:
    """A Postgres ARE for ``~*``: ``\\m(?:a|b)\\M``. Aliases are letters and spaces only (they
    come from :data:`INDIA_CITIES`), so nothing needs escaping; a space matches any run of
    whitespace."""
    body = "|".join(r"[[:space:]]+".join(a.split()) for a in aliases)
    return rf"\m(?:{body})\M"
